#! /usr/bin/python3
"""
Corrige erratas de transcripción en los ficheros SRT, VTT y HTML de los episodios.

Las correcciones se leen de un YAML (variable TYPOS_FILE u opción --typosfile):

    changes:
      "*":                  # todos los episodios
        "COID": "COIT"
      "020":                # solo ese episodio; prevalece sobre "*"
        "otra errata": "corrección"

- Se sustituyen palabras o frases completas, distinguiendo mayúsculas.
- Solo se modifica el texto hablado: nunca tiempos, hablantes, etiquetas,
  estilos, comentarios ni resúmenes.
- Para excluir un episodio de una corrección general: "COID": "COID".
"""

import argparse
import glob
import html
import logging
import os
import re
import sys
from pathlib import Path

import yaml

# Add parent directory to path for imports
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from diarization.changespeakers import get_epnumber, resolve_path
from tools.envvars import load_env_vars_from_directory
from tools.logs import logcfg

DEFAULT_PREFIX = "ep"
ALL_EPISODES = "*"
EXTENSIONS = ("srt", "vtt", "html")
CONTEXT_CHARS = 40

# Línea de tiempos de SRT/VTT seguida del texto, hasta la primera línea vacía
CUE_RE = re.compile(
    r"^(?P<head>[^\n]*-->[^\n]*\n)(?P<body>(?:[^\r\n][^\n]*(?:\n|\Z))+)", re.MULTILINE
)
# Partes del texto de un subtítulo que no se tocan: hablantes y etiquetas
CUE_FIXED_RE = re.compile(
    r"(?P<label><v\s+(?P<name>[^>\n]+)>(?P=name):"
    r"|</?[A-Za-z0-9][^>\n]*>"
    r"|^[ \t]*\[[^\]\n]+\]:)",
    re.MULTILINE,
)
PARAGRAPH_RE = re.compile(r"<p\b[^>]*>.*?</p>", re.DOTALL | re.IGNORECASE)
HTML_TAG_RE = re.compile(r"(<!--.*?-->|<[^>]+>)", re.DOTALL)
TIME_SPAN_RE = re.compile(r"""<span\b[^>]*\bclass=["']time["']""", re.IGNORECASE)
FIXED_SPAN_RE = re.compile(
    r"""<span\b[^>]*\bclass=["'](?:time|speaker-\d+)["']""", re.IGNORECASE
)


class UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader que rechaza claves repetidas en lugar de quedarse con la última."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if key in seen:
                raise ValueError(
                    f"Clave repetida {key!r} en la línea {key_node.start_mark.line + 1}"
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def normalize(text):
    return " ".join(text.split())


def term_regex(term):
    """Expresión para un término completo, con espacios flexibles entre palabras."""
    regex = r"\s+".join(re.escape(word) for word in term.split())
    if re.match(r"\w", term[0]):
        regex = r"(?<!\w)" + regex
    if re.match(r"\w", term[-1]):
        regex += r"(?!\w)"
    return regex


class Corrector:
    """Aplica todas las correcciones en una sola pasada, sin encadenarlas."""

    def __init__(self, mapping, escape=lambda text: text):
        self.mapping = {
            escape(normalize(old)): escape(normalize(new)) for old, new in mapping.items()
        }
        # Si la corrección contiene la errata ("Telefónica" -> "Telefónica España"),
        # el texto ya corregido se reconoce y se respeta al volver a ejecutar.
        protected = {
            new for old, new in self.mapping.items() if re.search(term_regex(old), new)
        }
        terms = sorted(set(self.mapping) | protected, key=len, reverse=True)
        self.regex = re.compile("|".join(term_regex(term) for term in terms))

    def find(self, text):
        """Genera (match, corrección) por cada errata encontrada en el texto."""
        for match in self.regex.finditer(text):
            old = normalize(match.group(0))
            new = self.mapping.get(old, old)
            if new != old:
                yield match, new

    def apply(self, text):
        """Devuelve el texto corregido y la lista de cambios con su contexto."""
        parts = []
        changes = []
        last = 0
        for match, new in self.find(text):
            start, end = match.span()
            parts += [text[last:start], new]
            last = end
            before = text[max(0, start - CONTEXT_CHARS):start]
            after = text[end:end + CONTEXT_CHARS]
            changes.append(normalize(f"{before}[{match.group(0)} -> {new}]{after}"))
        parts.append(text[last:])
        return "".join(parts), changes


def load_typos(typosfile):
    """Lee y valida el YAML. Devuelve {episodio: {errata: corrección}}."""
    with open(typosfile, "r", encoding="utf-8") as f:
        data = yaml.load(f, Loader=UniqueKeyLoader) or {}

    if not isinstance(data, dict):
        raise ValueError("El YAML debe contener un diccionario")
    raw_changes = data.get("changes", data) or {}
    if not isinstance(raw_changes, dict):
        raise ValueError("'changes' debe ser un diccionario")

    typos = {}
    for episode, mapping in raw_changes.items():
        if not isinstance(episode, str):
            raise ValueError(
                f"El episodio {episode!r} debe ir entre comillas (YAML altera "
                "números como 020)"
            )
        mapping = mapping or {}
        if not isinstance(mapping, dict):
            raise ValueError(f"Las correcciones de '{episode}' deben ser un diccionario")
        for old, new in mapping.items():
            if not isinstance(old, str) or not isinstance(new, str):
                raise ValueError(
                    f"Episodio '{episode}': pon entre comillas la errata y su "
                    f"corrección ({old!r}: {new!r})"
                )
            if not old.strip() or not new.strip():
                raise ValueError(
                    f"Episodio '{episode}': errata o corrección vacía ({old!r}: {new!r})"
                )
        typos[episode] = mapping

    for episode in typos:
        check_stable(episode, mapping_for_episode(typos, episode))
    return typos


def check_stable(episode, mapping):
    """Rechaza cadenas (A -> B, B -> C): cada ejecución daría un resultado distinto."""
    if not mapping:
        return
    corrector = Corrector(mapping)
    for old, new in mapping.items():
        if corrector.apply(normalize(new))[1]:
            raise ValueError(
                f"Episodio '{episode}': la corrección {old!r} -> {new!r} "
                "contiene otra errata de la lista"
            )


def mapping_for_episode(typos, episode):
    return {**typos.get(ALL_EPISODES, {}), **typos.get(episode, {})}


def split_cues(content):
    """Divide un SRT/VTT en trozos (texto, es_texto_hablado)."""
    pieces = []
    last = 0
    for cue in CUE_RE.finditer(content):
        pieces.append((content[last:cue.start("body")], False))
        body = cue.group("body")
        pos = 0
        for fixed in CUE_FIXED_RE.finditer(body):
            pieces.append((body[pos:fixed.start()], True))
            pieces.append((fixed.group(0), False))
            pos = fixed.end()
        pieces.append((body[pos:], True))
        last = cue.end()
    pieces.append((content[last:], False))
    return pieces


def split_html(content):
    """Divide un HTML en trozos (texto, es_texto_hablado)."""
    pieces = []
    last = 0
    for paragraph in PARAGRAPH_RE.finditer(content):
        # Los párrafos de transcripción son los que tienen marca de tiempo
        if not TIME_SPAN_RE.search(paragraph.group(0)):
            continue
        pieces.append((content[last:paragraph.start()], False))
        spans = []  # por cada <span> abierto, si su contenido es intocable
        for token in HTML_TAG_RE.split(paragraph.group(0)):
            if not token.startswith("<"):
                pieces.append((token, not any(spans)))
                continue
            pieces.append((token, False))
            if re.match(r"<span\b", token, re.IGNORECASE):
                spans.append(bool(FIXED_SPAN_RE.match(token)))
            elif re.match(r"</span\b", token, re.IGNORECASE) and spans:
                spans.pop()
        last = paragraph.end()
    pieces.append((content[last:], False))
    return pieces


def find_split_typos(pieces, corrector):
    """Busca frases repartidas entre varios trozos, que no se pueden corregir."""
    joined = ""
    boundaries = []
    for text, spoken in pieces:
        # En HTML los corchetes del hablante quedan fuera de su <span>
        text = re.sub(r"^\s*\]:|\[\s*$", "", text).strip() if spoken else ""
        if text:
            joined += text + "\n"
            boundaries.append(len(joined) - 1)
    boundaries = set(boundaries)
    return [
        normalize(match.group(0))
        for match, _ in corrector.find(joined)
        if any(pos in boundaries for pos in range(*match.span()))
    ]


def fix_content(content, extension, mapping):
    """Devuelve (contenido corregido, cambios, frases partidas sin corregir)."""
    if extension == "srt":
        corrector = Corrector(mapping)
    else:  # En VTT y HTML los caracteres &, < y > están escapados
        corrector = Corrector(mapping, lambda text: html.escape(text, quote=False))
    pieces = split_html(content) if extension == "html" else split_cues(content)

    fixed = []
    changes = []
    for text, spoken in pieces:
        if spoken:
            text, piece_changes = corrector.apply(text)
            changes += piece_changes
        fixed.append(text)
    return "".join(fixed), changes, find_split_typos(pieces, corrector)


def process_files(workdir, prefix, typos, dry_run=False):
    """Corrige los ficheros del directorio. Devuelve {extensión: (ficheros, cambios)}."""
    totals = {}
    for extension in EXTENSIONS:
        files = 0
        replacements = 0
        pattern = os.path.join(glob.escape(workdir), f"{glob.escape(prefix)}*.{extension}")
        for path in sorted(glob.glob(pattern)):
            epnumber = get_epnumber(path, prefix)
            mapping = mapping_for_episode(typos, epnumber) if epnumber else {}
            if not mapping:
                continue

            # newline="" conserva los finales de línea originales
            with open(path, "r", encoding="utf-8", newline="") as f:
                content = f.read()
            fixed, changes, split = fix_content(content, extension, mapping)

            for phrase in split:
                logging.warning(
                    "%s: '%s' está repartido entre dos fragmentos; corrígelo a mano",
                    path, phrase,
                )
            if not changes:
                continue
            if not dry_run:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    f.write(fixed)

            files += 1
            replacements += len(changes)
            logging.info(
                "%s %s (%d cambios)",
                "Se corregiría" if dry_run else "Corregido", path, len(changes),
            )
            for change in changes:
                logging.log(logging.INFO if dry_run else logging.DEBUG, "    %s", change)
        totals[extension] = (files, replacements)
    return totals


def get_pars(defaults, argv=None):
    parser = argparse.ArgumentParser(
        description="Corrige erratas en los ficheros SRT, VTT y HTML de los episodios"
    )
    parser.add_argument(
        "--typosfile", default=defaults["typosfile"],
        help="YAML con las correcciones por episodio (por defecto, TYPOS_FILE)",
    )
    parser.add_argument(
        "--workdir", default=defaults["workdir"],
        help="Directorio con las transcripciones (por defecto, PODCAST_WORKDIR)",
    )
    parser.add_argument(
        "--prefix", default=defaults["prefix"],
        help="Prefijo de los ficheros de episodio (por defecto, PODCAST_PREFIX)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Muestra los cambios en su contexto sin escribir nada",
    )
    return parser.parse_args(argv)


def main(argv=None):
    repo_root = str(Path(__file__).resolve().parents[1])
    load_env_vars_from_directory(os.path.join(repo_root, ".env"))

    args = get_pars(
        {
            "typosfile": os.getenv("TYPOS_FILE", ""),
            "workdir": os.getenv("PODCAST_WORKDIR", repo_root),
            "prefix": os.getenv("PODCAST_PREFIX", DEFAULT_PREFIX),
        },
        argv,
    )
    if not args.typosfile:
        raise ValueError("TYPOS_FILE no está definida y no se ha indicado --typosfile")

    typosfile = resolve_path(args.typosfile)
    workdir = resolve_path(args.workdir)
    if not os.path.isdir(workdir):
        raise FileNotFoundError(f"No existe el directorio de trabajo '{workdir}'")

    typos = load_typos(typosfile)
    totals = process_files(workdir, args.prefix, typos, args.dry_run)
    logging.info(
        "%s: %s",
        "Simulación, no se ha escrito nada" if args.dry_run else "Terminado",
        ", ".join(
            f"{files} {extension.upper()} ({replacements} cambios)"
            for extension, (files, replacements) in totals.items()
        ),
    )


if __name__ == "__main__":
    logcfg(__file__)
    try:
        main()
    except (ValueError, OSError, yaml.YAMLError) as exc:
        logging.error("%s", exc)
        sys.exit(1)
