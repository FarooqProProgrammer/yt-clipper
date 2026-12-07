import shutil
import subprocess
from pathlib import Path

import pytest

from render import (RenderError, ass_color, ass_time, build_ass, build_render_command, normalize_segments,
                    render_project)


def test_normalize_segments_clamps_and_drops():
    assert normalize_segments([{"start": -1, "end": 2}, {"start": 5, "end": 5.01}, {"start": 8, "end": 99}], 10) == [(0, 2), (8, 10)]


def test_normalize_segments_empty_raises():
    with pytest.raises(RenderError):
        normalize_segments([], 10)


def test_ass_color_and_time():
    assert ass_color("#ff8000") == "&H000080FF"
    assert ass_color("red") == "&H00FFFFFF"
    assert ass_time(3661.5) == "1:01:01.50"


def test_build_ass_positions_size_and_escaping():
    text = build_ass([{"text": "Hi {x}\nthere", "start": 1, "end": 2.5, "color": "#ffffff", "size": 44, "position": "center"}], 1080, 1920)
    assert "PlayResX: 1080" in text and "PlayResY: 1920" in text
    assert "0:00:01.00,0:00:02.50" in text
    assert "\\an5" in text and "\\fs117" in text
    assert "Hi \\{x\\}\\Nthere" in text


def test_build_ass_bottom_margin_and_skips_empty():
    text = build_ass([
        {"text": "Low", "start": 0, "end": 1, "color": "#00ff00", "size": 36, "position": "bottom"},
        {"text": "  ", "start": 0, "end": 1, "color": "#ffffff", "size": 36, "position": "bottom"},
        {"text": "Backwards", "start": 2, "end": 2, "color": "#ffffff", "size": 36, "position": "bottom"},
    ], 1920, 1080)
    dialogue = [line for line in text.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogue) == 1
    assert "\\an2" in dialogue[0] and "\\c&H0000FF00&" in dialogue[0] and "\\fs54" in dialogue[0]
    assert ",161,," in dialogue[0]  # MarginV = round(0.18 * 1080 - 0.61 * 54)
    assert "BorderStyle" in text and "&H58000000" in text


def test_build_ass_bottom_margin_matches_editor_box_centre():
    text = build_ass([{"text": "Hi", "start": 0, "end": 1, "color": "#ffffff", "size": 44, "position": "bottom"}], 1080, 1920)
    dialogue = next(line for line in text.splitlines() if line.startswith("Dialogue:"))
    assert "\\fs117" in dialogue
    assert dialogue.split(",")[7] == "274"  # MarginV = round(0.18 * 1920 - 0.61 * 117)


def test_command_has_trim_concat_crop_for_each_segment():
    cmd = build_render_command(Path("src.mp4"), {"segments": [{"start": 0, "end": 2}, {"start": 4, "end": 6}], "aspectRatio": "9:16"}, 10, True, "out.mp4", None)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.count("[0:v]trim=start=") == 2 and graph.count("[0:a]atrim=start=") == 2
    assert "concat=n=2:v=1:a=1" in graph
    assert "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920" in graph
    assert cmd[-1] == "out.mp4"


def test_command_uses_relative_subtitles():
    cmd = build_render_command(Path("D:/m/src.mp4"), {"segments": [{"start": 0, "end": 2}]}, 10, True, "out.mp4", "captions.ass")
    assert "subtitles=captions.ass" in cmd[cmd.index("-filter_complex") + 1]


def test_no_audio_drops_audio_stream():
    cmd = build_render_command(Path("s.mp4"), {"segments": [{"start": 0, "end": 2}]}, 10, False, "o.mp4", None)
    assert "-an" in cmd and "atrim" not in " ".join(cmd)


def test_muted_drops_audio_and_volume_scales():
    muted = build_render_command(Path("s.mp4"), {"segments": [{"start": 0, "end": 2}], "audio": {"muted": True}}, 10, True, "o.mp4", None)
    assert "-an" in muted
    half = build_render_command(Path("s.mp4"), {"segments": [{"start": 0, "end": 2}], "audio": {"volume": 50}}, 10, True, "o.mp4", None)
    assert "volume=0.5" in half[half.index("-filter_complex") + 1]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_render_project_produces_mp4(tmp_path):
    from storyboard import probe_video

    source = tmp_path / "source.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=4",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-shortest",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-y", str(source)], check=True, timeout=60)
    timeline = {
        "segments": [{"id": "a", "start": 0, "end": 1}, {"id": "b", "start": 2.5, "end": 3.5}],
        "captions": [{"id": "c", "text": "Hello", "start": 0.2, "end": 1.5, "color": "#ffcc00", "size": 40, "position": "bottom"}],
        "overlays": [{"id": "o"}],
        "aspectRatio": "1:1",
    }
    progress: list[float] = []
    output = tmp_path / "out" / "render.mp4"
    warnings = render_project(source, timeline, 4.0, True, output, progress.append)
    assert output.is_file()
    # Work dir lives beside the output (same-drive atomic rename) and is cleaned up afterwards.
    assert [path.name for path in output.parent.iterdir()] == ["render.mp4"]
    duration, has_audio = probe_video(output)
    assert abs(duration - 2.0) <= 0.15 and has_audio
    assert progress and max(progress) >= 0.9
    assert warnings == ["overlays_skipped"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_render_project_video_only_source(tmp_path):
    from storyboard import probe_video

    source = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(source)], check=True, timeout=60)
    output = tmp_path / "silent-out.mp4"
    warnings = render_project(source, {"segments": [{"start": 0, "end": 1}], "aspectRatio": "9:16"}, 2.0, False,
                              output, lambda _: None)
    duration, has_audio = probe_video(output)
    assert abs(duration - 1.0) <= 0.15 and not has_audio and warnings == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_render_project_failure_reports_stderr(tmp_path):
    with pytest.raises(RenderError, match="Render failed"):
        render_project(tmp_path / "missing.mp4", {"segments": [{"start": 0, "end": 1}]}, 2.0, True,
                       tmp_path / "out.mp4", lambda _: None)
    assert not (tmp_path / "out.mp4").exists()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_render_project_times_out(tmp_path, monkeypatch):
    import render

    monkeypatch.setattr(render, "RENDER_TIMEOUT_SEC", 0.2)
    with pytest.raises(RenderError, match="Render timed out"):
        # Real-time input (-re equivalent) keeps FFmpeg busy well past the timeout.
        render._run_ffmpeg(["ffmpeg", "-nostdin", "-re", "-f", "lavfi", "-i", "testsrc=duration=30", "-f", "null", "-"],
                           tmp_path, 30.0, lambda _: None)
