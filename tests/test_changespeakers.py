import pytest

from diarization.changespeakers import (
    change_speaker_in_html_file,
    change_speaker_in_srt_file,
    change_speaker_in_vtt_file,
    find_reused_names,
    process_vtt_files,
)

SWAP = {"Ana": "Luis", "Luis": "Ana"}


def rename(tmp_path, function, text, mapping):
    path = tmp_path / "subject"
    path.write_text(text, encoding="utf-8")
    count = function(str(path), mapping)
    return count, path.read_text(encoding="utf-8")


def test_change_speaker_in_vtt_file_updates_voice_tags_and_prefixes(tmp_path):
    vtt_file = tmp_path / "gr012_whisper_es.vtt"
    vtt_file.write_text(
        """WEBVTT

00:00:01.000 --> 00:00:02.000
<v Unknown 1>Texto uno.</v>

00:00:02.000 --> 00:00:03.000
[Unknown 1]: Texto dos.

00:00:03.000 --> 00:00:04.000
<v Unknown 1>Unknown 1: Texto tres.</v>
""",
        encoding="utf-8",
    )

    replacements = change_speaker_in_vtt_file(
        str(vtt_file), {"Unknown 1": "David Calle"}
    )

    assert replacements == 4
    assert vtt_file.read_text(encoding="utf-8") == """WEBVTT

00:00:01.000 --> 00:00:02.000
<v David Calle>Texto uno.</v>

00:00:02.000 --> 00:00:03.000
[David Calle]: Texto dos.

00:00:03.000 --> 00:00:04.000
<v David Calle>David Calle: Texto tres.</v>
"""


def test_process_vtt_files_uses_episode_number(tmp_path):
    matching_file = tmp_path / "gr012_whisper_es.vtt"
    other_file = tmp_path / "gr011_whisper_es.vtt"
    matching_file.write_text("<v Unknown 1>Texto.</v>\n", encoding="utf-8")
    other_file.write_text("<v Unknown 1>Texto.</v>\n", encoding="utf-8")

    files, replacements = process_vtt_files(
        str(tmp_path), "gr", {"012": {"Unknown 1": "David Calle"}}
    )

    assert files == 1
    assert replacements == 1
    assert matching_file.read_text(encoding="utf-8") == "<v David Calle>Texto.</v>\n"
    assert other_file.read_text(encoding="utf-8") == "<v Unknown 1>Texto.</v>\n"


def test_swap_in_srt(tmp_path):
    text = (
        "1\n00:00:01,000 --> 00:00:02,000\n[Ana]: uno [Ana]: x\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\n[Luis]: dos\n\n"
    )
    count, result = rename(tmp_path, change_speaker_in_srt_file, text, SWAP)
    assert count == 2
    assert "[Luis]: uno [Ana]: x" in result
    assert "[Ana]: dos" in result


def test_swap_in_vtt(tmp_path):
    text = "<v Ana>Ana: uno</v>\n<v Luis>dos</v>\n[Ana]: tres\n"
    assert rename(tmp_path, change_speaker_in_vtt_file, text, SWAP) == (
        4, "<v Luis>Luis: uno</v>\n<v Ana>dos</v>\n[Luis]: tres\n"
    )


def test_swap_in_html(tmp_path):
    text = (
        '<body><!-- Ana ha hablado 00:10 en el segmento -->'
        '<span class="speaker-0">\n Ana\n</span>'
        '<!-- Luis ha hablado 00:20 en el segmento -->'
        '<span class="speaker-1">Luis</span></body>'
    )
    count, result = rename(tmp_path, change_speaker_in_html_file, text, SWAP)
    assert count == 4
    assert '<span class="speaker-0">\n Luis\n</span>' in result
    assert '<span class="speaker-1">Ana</span>' in result
    assert "<li>Luis: 0:10</li><li>Ana: 0:20</li>" in result


def test_html_does_not_change_longer_names(tmp_path):
    text = '<span class="speaker-0">Unknown 10</span>'
    assert rename(
        tmp_path, change_speaker_in_html_file, text, {"Unknown 1": "Ana"}
    ) == (0, text)


@pytest.mark.parametrize("new", ["3CPO", r"a\d", r"\1"])
def test_vtt_new_name_is_literal(tmp_path, new):
    assert rename(
        tmp_path, change_speaker_in_vtt_file, "<v Ana>Ana: uno</v>\n", {"Ana": new}
    ) == (2, f"<v {new}>{new}: uno</v>\n")


def test_vtt_escaped_names(tmp_path):
    text = "<v Ana & Luis>Ana &amp; Luis: uno</v>\n<v Ana &amp; Luis>dos</v>\n"
    count, result = rename(
        tmp_path, change_speaker_in_vtt_file, text, {"Ana & Luis": "Eva & Leo"}
    )
    assert count == 3
    assert result == (
        "<v Eva &amp; Leo>Eva &amp; Leo: uno</v>\n<v Eva &amp; Leo>dos</v>\n"
    )


def test_find_reused_names():
    assert find_reused_names(SWAP) == ["Ana", "Luis"]
    assert find_reused_names({"Unknown 1": "Ana", "Eva": "Eva"}) == []
