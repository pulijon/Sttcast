#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Uso:
  scripts/get_vtt_from_srt_dir.bash [opciones] DIRECTORIO [-- opciones_get_vtt]

Genera ficheros .vtt para todos los .srt de DIRECTORIO si no existe ya
el .vtt correspondiente. Usa get_vtt_from_srt.py.

Opciones:
  -r, --recursive      Busca .srt recursivamente.
  -f, --force          Regenera también los .vtt existentes.
  -n, --dry-run        Muestra lo que haría sin escribir ficheros.
      --python CMD     Intérprete Python a usar (por defecto: python3).
      --converter FILE Ruta a get_vtt_from_srt.py.
  -h, --help           Muestra esta ayuda.

Ejemplos:
  scripts/get_vtt_from_srt_dir.bash web/NoGit/site
  scripts/get_vtt_from_srt_dir.bash --recursive web/NoGit/site
  scripts/get_vtt_from_srt_dir.bash web/NoGit/site -- --speaker-mode both
EOF
}

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "${script_dir}/.." && pwd)"

recursive=false
force=false
dry_run=false
python_cmd="${PYTHON:-python3}"
converter="${repo_root}/get_vtt_from_srt.py"
directory=""
converter_args=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        -r|--recursive)
            recursive=true
            shift
            ;;
        -f|--force)
            force=true
            shift
            ;;
        -n|--dry-run)
            dry_run=true
            shift
            ;;
        --python)
            if [[ $# -lt 2 ]]; then
                echo "Error: --python requiere un argumento" >&2
                exit 2
            fi
            python_cmd="$2"
            shift 2
            ;;
        --converter)
            if [[ $# -lt 2 ]]; then
                echo "Error: --converter requiere un argumento" >&2
                exit 2
            fi
            converter="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --)
            shift
            converter_args=("$@")
            break
            ;;
        -*)
            echo "Error: opción no reconocida: $1" >&2
            usage >&2
            exit 2
            ;;
        *)
            if [[ -n "$directory" ]]; then
                echo "Error: solo se admite un directorio" >&2
                usage >&2
                exit 2
            fi
            directory="$1"
            shift
            ;;
    esac
done

if [[ -z "$directory" ]]; then
    echo "Error: falta el directorio" >&2
    usage >&2
    exit 2
fi

if [[ ! -d "$directory" ]]; then
    echo "Error: no es un directorio: $directory" >&2
    exit 1
fi

if [[ ! -f "$converter" ]]; then
    echo "Error: no se encuentra el conversor: $converter" >&2
    exit 1
fi

find_args=("$directory")
if [[ "$recursive" == false ]]; then
    find_args+=("-maxdepth" "1")
fi
find_args+=("-type" "f" "-name" "*.srt" "-print0")

generated=0
skipped=0
failed=0

while IFS= read -r -d '' srt_file; do
    vtt_file="${srt_file%.*}.vtt"

    if [[ -f "$vtt_file" && "$force" == false ]]; then
        echo "Omitido: $vtt_file ya existe"
        skipped=$((skipped + 1))
        continue
    fi

    cmd=("$python_cmd" "$converter" "$srt_file" "-o" "$vtt_file")
    if [[ "$force" == true ]]; then
        cmd+=("--force")
    fi
    cmd+=("${converter_args[@]}")

    if [[ "$dry_run" == true ]]; then
        printf '[DRY-RUN]'
        printf ' %q' "${cmd[@]}"
        printf '\n'
        generated=$((generated + 1))
        continue
    fi

    if "${cmd[@]}"; then
        generated=$((generated + 1))
    else
        echo "Error generando VTT desde: $srt_file" >&2
        failed=$((failed + 1))
    fi
done < <(find -H "${find_args[@]}")

echo "Resumen: generados=${generated} omitidos=${skipped} errores=${failed}"

if [[ "$failed" -gt 0 ]]; then
    exit 1
fi
