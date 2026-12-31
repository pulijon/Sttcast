import pytest

from typos.fixtypos import fix_content, load_typos, process_files

COIT = {"COID": "COIT"}


def fix(content, extension, mapping):
    return fix_content(content, extension, mapping)[0]


def cue(text):
    return f"1\n00:00:01,000 --> 00:00:02,000\n{text}\n"


def write_yaml(tmp_path, text):
    path = tmp_path / "typosfile.yml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_whole_words_and_case():
    assert fix(cue("COID, COIDE coid (COID)"), "srt", COIT) == cue("COIT, COIDE coid (COIT)")


def test_srt_keeps_speaker_index_times_and_line_endings():
    text = "\r\n1\r\n00:00:01,000 --> 00:00:02,000\r\n[COID]:  el COID\r\n\r\n"
    assert fix(text, "srt", {**COIT, "1": "9", "00": "7"}) == text.replace("el COID", "el COIT")


def test_vtt_keeps_header_notes_and_voices():
    text = (
        "WEBVTT COID\n\nNOTE COID\n\n00:01.000 --> 00:02.000\n"
        "<v COID>COID: el COID</v>\n"
    )
    assert fix(text, "vtt", {**COIT, "v": "x"}) == text.replace("el COID", "el COIT")


def test_html_only_changes_spoken_text():
    text = (
        "<style>.COID{}</style><p>COID</p><!-- COID -->\n<p>\n"
        '<span class="time">[COID]<audio src="COID.mp3"></audio></span><!-- COID -->\n'
        '<span><div>[<span class="speaker-0">COID</span>]: el COID &amp; '
        '<span class="low">COID</span></div></span></p>'
    )
    expected = text.replace("el COID", "el COIT").replace('"low">COID', '"low">COIT')
    assert fix(text, "html", COIT) == expected


def test_vtt_entities():
    text = "00:01.000 --> 00:02.000\n<v Ana>AT&amp;T</v>\n"
    assert fix(text, "vtt", {"AT&T": "R&D"}) == text.replace("AT&amp;T", "R&amp;D")


def test_html_entities():
    text = '<p><span class="time">0</span> AT&amp;T</p>'
    assert "R&amp;D" in fix(text, "html", {"AT&T": "R&D"})


def test_single_pass_longest_first_and_punctuation():
    mapping = {"ECHIT": "ETSIT", "ECHIT UPM": "ETSIT-UPM", "I+.D.": "I+D"}
    assert fix(cue("ECHIT UPM, ECHIT, I+.D."), "srt", mapping) == cue("ETSIT-UPM, ETSIT, I+D")


def test_correction_containing_the_typo_is_idempotent():
    mapping = {"Telefónica": "Telefónica España"}
    once = fix(cue("Telefónica"), "srt", mapping)
    assert once == cue("Telefónica España")
    assert fix(once, "srt", mapping) == once


def test_split_phrase_is_reported_not_changed():
    text = cue("[Ana]: andy") + "\n" + cue("[Ana]: biela")
    fixed, changes, split = fix_content(text, "srt", {"andy biela": "Ondiviela"})
    assert (fixed, changes, split) == (text, [], ["andy biela"])

    text = '<p><span class="time">0</span> andy <span class="low">biela</span></p>'
    fixed, changes, split = fix_content(text, "html", {"andy biela": "Ondiviela"})
    assert (fixed, changes, split) == (text, [], ["andy biela"])


@pytest.mark.parametrize(
    "text",
    [
        'changes:\n  020:\n    "a": "b"\n',
        'changes:\n  "020":\n    NO: "b"\n',
        'changes:\n  "020":\n    "a": ""\n',
        'changes:\n  "020":\n    "a": "b"\n    "a": "c"\n',
        'changes:\n  "*":\n    "a": "b"\n  "020":\n    "b": "c"\n',
    ],
)
def test_invalid_yaml_is_rejected(tmp_path, text):
    with pytest.raises(ValueError):
        load_typos(write_yaml(tmp_path, text))


def test_process_files_global_override_and_dry_run(tmp_path):
    typos = load_typos(write_yaml(
        tmp_path,
        'changes:\n  "*":\n    "COID": "COIT"\n  "021":\n    "COID": "COID"\n',
    ))
    first = tmp_path / "gr020_whisper_es.srt"
    exempt = tmp_path / "gr021_whisper_es.srt"
    for path in (first, exempt):
        path.write_text(cue("COID"), encoding="utf-8")

    assert process_files(str(tmp_path), "gr", typos, dry_run=True)["srt"] == (1, 1)
    assert first.read_text(encoding="utf-8") == cue("COID")

    assert process_files(str(tmp_path), "gr", typos)["srt"] == (1, 1)
    assert first.read_text(encoding="utf-8") == cue("COIT")
    assert exempt.read_text(encoding="utf-8") == cue("COID")
    assert process_files(str(tmp_path), "gr", typos)["srt"] == (0, 0)
