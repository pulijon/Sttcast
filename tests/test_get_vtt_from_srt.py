from get_vtt_from_srt import parse_srt, render_cue_text, srt_to_vtt


def test_srt_to_vtt_uses_speaker_as_voice():
    srt = """1
00:00:01,660 --> 00:00:28,950
[Lola Sambl\u00e1s]:  Est\u00e1s a punto de escuchar.

2
00:00:29,420 --> 00:00:57,990
[\u00d3scar Garc\u00eda]:  Hoy hablamos con Joaqu\u00edn.
"""

    assert srt_to_vtt(srt) == """WEBVTT

00:00:01.660 --> 00:00:28.950
<v Lola Sambl\u00e1s>Est\u00e1s a punto de escuchar.</v>

00:00:29.420 --> 00:00:57.990
<v \u00d3scar Garc\u00eda>Hoy hablamos con Joaqu\u00edn.</v>
"""


def test_parse_srt_tolerates_missing_identifier():
    cues = parse_srt("""00:00:01,6 --> 00:00:02,95
[Speaker 1]: Text
""")

    assert len(cues) == 1
    assert cues[0].identifier is None
    assert cues[0].start == "00:00:01.600"
    assert cues[0].end == "00:00:02.950"


def test_render_cue_text_speaker_modes():
    text = "[Alice]: Hello <world>"

    assert render_cue_text(text, "voice") == "<v Alice>Hello &lt;world&gt;</v>"
    assert render_cue_text(text, "prefix") == "Alice: Hello &lt;world&gt;"
    assert render_cue_text(text, "both") == "<v Alice>Alice: Hello &lt;world&gt;</v>"
    assert render_cue_text(text, "none") == "Hello &lt;world&gt;"
