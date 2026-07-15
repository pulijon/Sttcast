#!/usr/bin/env python3
"""
Convierte subtitulos SRT a WebVTT preservando el hablante.

El formato SRT esperado por defecto es el que genera STTCast:

    [Nombre del hablante]: texto del cue

En la salida WebVTT el nombre se usa como etiqueta de voz:

    <v Nombre del hablante>texto del cue</v>
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from dataclasses import dataclass
from pathlib import Path


SRT_TIME_RE = re.compile(
    r"^(?P<start>\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*"
    r"(?P<end>\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})(?P<settings>.*)$"
)
SPEAKER_RE = re.compile(r"^\s*\[(?P<speaker>[^\]]+)\]\s*:\s*(?P<text>.*)$", re.DOTALL)


@dataclass
class Cue:
    identifier: str | None
    start: str
    end: str
    settings: str
    text: str


def normalize_timestamp(value: str) -> str:
    """Convierte un timestamp SRT en timestamp WebVTT."""
    timestamp = value.strip().replace(",", ".")
    time_part, millis = timestamp.split(".", 1)
    millis = (millis + "000")[:3]
    fields = time_part.split(":")
    if len(fields) != 3:
        raise ValueError(f"Timestamp no valido: {value!r}")
    hours, minutes, seconds = (int(field) for field in fields)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis}"


def parse_srt(content: str) -> list[Cue]:
    """Parsea un SRT tolerando indices ausentes y saltos CRLF/LF."""
    normalized = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = [block for block in re.split(r"\n\s*\n", normalized.strip()) if block.strip()]
    cues: list[Cue] = []

    for block_no, block in enumerate(blocks, start=1):
        lines = block.splitlines()
        if not lines:
            continue

        identifier: str | None = None
        timing_line_index = 0
        if "-->" not in lines[0]:
            identifier = lines[0].strip() or None
            timing_line_index = 1

        if timing_line_index >= len(lines):
            raise ValueError(f"Bloque SRT incompleto en posicion {block_no}")

        match = SRT_TIME_RE.match(lines[timing_line_index].strip())
        if not match:
            raise ValueError(f"Linea de tiempo SRT no valida en bloque {identifier or block_no!r}")

        text_lines = lines[timing_line_index + 1 :]
        cues.append(
            Cue(
                identifier=identifier,
                start=normalize_timestamp(match.group("start")),
                end=normalize_timestamp(match.group("end")),
                settings=match.group("settings").strip(),
                text="\n".join(text_lines).strip(),
            )
        )

    return cues


def split_speaker(text: str) -> tuple[str | None, str]:
    """Extrae '[Hablante]:' del inicio del texto si existe."""
    match = SPEAKER_RE.match(text)
    if not match:
        return None, text.strip()
    speaker = re.sub(r"\s+", " ", match.group("speaker")).strip()
    cue_text = match.group("text").strip()
    return speaker or None, cue_text


def sanitize_voice_name(speaker: str) -> str:
    """Evita cerrar accidentalmente la etiqueta <v ...>."""
    return re.sub(r"\s+", " ", speaker.replace("<", "").replace(">", "")).strip()


def render_cue_text(
    text: str,
    speaker_mode: str = "voice",
    default_speaker: str | None = None,
) -> str:
    speaker, cue_text = split_speaker(text)
    if speaker is None and default_speaker:
        speaker = default_speaker

    escaped_text = html.escape(cue_text, quote=False)

    if not speaker or speaker_mode == "none":
        return escaped_text

    escaped_speaker = html.escape(speaker, quote=False)
    if speaker_mode == "prefix":
        return f"{escaped_speaker}: {escaped_text}"

    voice_name = sanitize_voice_name(speaker)
    if speaker_mode == "both":
        return f"<v {voice_name}>{escaped_speaker}: {escaped_text}</v>"

    return f"<v {voice_name}>{escaped_text}</v>"


def srt_to_vtt(
    content: str,
    speaker_mode: str = "voice",
    default_speaker: str | None = None,
    keep_identifiers: bool = False,
    notes: list[str] | None = None,
) -> str:
    cues = parse_srt(content)
    lines = ["WEBVTT", ""]

    for note in notes or []:
        lines.append(f"NOTE {note}")
        lines.append("")

    for cue in cues:
        if keep_identifiers and cue.identifier:
            lines.append(cue.identifier)

        timing = f"{cue.start} --> {cue.end}"
        if cue.settings:
            timing = f"{timing} {cue.settings}"
        lines.append(timing)
        lines.append(render_cue_text(cue.text, speaker_mode, default_speaker))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def default_output_path(input_path: Path) -> Path:
    return input_path.with_suffix(".vtt")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convierte un fichero SRT a WebVTT usando '[Hablante]:' como informacion de voz."
    )
    parser.add_argument("input_srt", type=Path, help="Fichero .srt de entrada.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Fichero .vtt de salida. Por defecto usa el mismo nombre con extension .vtt.",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="Escribe el VTT en stdout en lugar de crear un fichero.",
    )
    parser.add_argument(
        "-f",
        "--force",
        action="store_true",
        help="Sobrescribe el fichero de salida si ya existe.",
    )
    parser.add_argument(
        "--encoding",
        default="utf-8",
        help="Codificacion del SRT de entrada y del VTT de salida. Por defecto: utf-8.",
    )
    parser.add_argument(
        "--speaker-mode",
        choices=["voice", "prefix", "both", "none"],
        default="voice",
        help=(
            "Como representar el hablante: voice usa <v Hablante>, prefix deja "
            "'Hablante: texto', both combina ambos y none elimina la marca. Por defecto: voice."
        ),
    )
    parser.add_argument(
        "--default-speaker",
        help="Hablante a usar en cues sin marca '[Hablante]:'.",
    )
    parser.add_argument(
        "--keep-identifiers",
        action="store_true",
        help="Conserva el indice/identificador SRT como identificador WebVTT.",
    )
    parser.add_argument(
        "--note",
        action="append",
        default=[],
        help="Anade una nota NOTE al encabezado WebVTT. Puede repetirse.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)

    input_path = args.input_srt
    if not input_path.is_file():
        raise FileNotFoundError(f"No existe el SRT de entrada: {input_path}")

    output_path = args.output or default_output_path(input_path)
    if args.stdout and args.output:
        raise ValueError("No combines --stdout con --output.")
    if not args.stdout and output_path.exists() and not args.force:
        raise FileExistsError(f"El fichero de salida ya existe: {output_path}. Usa --force.")

    content = input_path.read_text(encoding=args.encoding)
    vtt = srt_to_vtt(
        content,
        speaker_mode=args.speaker_mode,
        default_speaker=args.default_speaker,
        keep_identifiers=args.keep_identifiers,
        notes=args.note,
    )

    if args.stdout:
        sys.stdout.write(vtt)
        return 0

    output_path.write_text(vtt, encoding=args.encoding)
    print(f"VTT generado: {output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
