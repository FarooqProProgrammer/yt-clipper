"""Render an editor timeline to MP4 with FFmpeg, burning captions in via an ASS subtitle file."""

import math
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

RENDER_TIMEOUT_SEC = 1800
MIN_SEGMENT_SEC = 0.05
OUTPUT_SIZES: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}
DEFAULT_ASPECT = "16:9"
SUBTITLES_NAME = "captions.ass"
OUTPUT_NAME = "output.mp4"
_HEX_COLOR = re.compile(r"#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})")


class RenderError(Exception):
    pass


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def normalize_segments(segments: list[dict], duration: float) -> list[tuple[float, float]]:
    """Clamp segments to the source, drop slivers, and keep timeline order."""
    output = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        start, end = _number(segment.get("start")), _number(segment.get("end"))
        if start is None or end is None:
            continue
        start, end = max(0.0, start), min(float(duration), end)
        if end - start >= MIN_SEGMENT_SEC:
            output.append((start, end))
    if not output:
        raise RenderError("Timeline has no segments to render")
    return output


def ass_color(hex_color: str) -> str:
    match = _HEX_COLOR.fullmatch(hex_color) if isinstance(hex_color, str) else None
    if not match:
        return "&H00FFFFFF"
    red, green, blue = (part.upper() for part in match.groups())
    return f"&H00{blue}{green}{red}"


def ass_time(seconds: float) -> str:
    centiseconds = max(0, round(seconds * 100))
    hours, rest = divmod(centiseconds, 360000)
    minutes, rest = divmod(rest, 6000)
    secs, cs = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _escape_ass(text: str) -> str:
    text = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N")


def _caption_events(captions: list[dict]) -> list[dict]:
    events = []
    for caption in captions or []:
        if not isinstance(caption, dict):
            continue
        text = caption.get("text")
        start, end = _number(caption.get("start")), _number(caption.get("end"))
        if not isinstance(text, str) or not text.strip() or start is None or end is None or end <= start:
            continue
        events.append({**caption, "text": text.strip(), "start": start, "end": end})
    return events


def build_ass(captions: list[dict], width: int, height: int) -> str:
    """Captions match the editor preview: bold, centred, ~82% wide, translucent black box."""
    margin_h = round(width * 0.09)
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 1",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Arial,{round(44 * height / 720)},&H00FFFFFF,&H00FFFFFF,&H58000000,&H58000000,-1,0,0,0,"
        f"100,100,0,0,3,0,0,2,{margin_h},{margin_h},{round(height * 0.12)},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for caption in _caption_events(captions):
        size = _number(caption.get("size")) or 44
        font_size = round(size * height / 720)
        center = caption.get("position") == "center"
        # Bottom: puts a single-line box centre at ~0.82*H, where the editor preview draws it.
        align, margin_v = ("\\an5", 0) if center else ("\\an2", max(0, round(0.18 * height - 0.61 * font_size)))
        # In BorderStyle=3 the outline width is the box padding; the editor pads ~0.175*fs per side.
        overrides = f"{align}\\c{ass_color(caption.get('color'))}&\\fs{font_size}\\bord{max(1, round(font_size * 0.18))}"
        lines.append(f"Dialogue: 0,{ass_time(caption['start'])},{ass_time(caption['end'])},Default,,"
                     f"{margin_h},{margin_h},{margin_v},,{{{overrides}}}{_escape_ass(caption['text'])}")
    return "\n".join(lines) + "\n"


def _seconds(value: float) -> str:
    return f"{value:.3f}"


def _audio_settings(timeline: dict) -> tuple[bool, float]:
    audio = timeline.get("audio") if isinstance(timeline.get("audio"), dict) else {}
    volume = _number(audio.get("volume"))
    volume = 100.0 if volume is None else min(100.0, max(0.0, volume))
    return bool(audio.get("muted")), volume / 100


def build_render_command(source: Path, timeline: dict, duration: float, has_audio: bool, output_name: str,
                         subtitles_name: str | None) -> list[str]:
    segments = normalize_segments(timeline.get("segments") or [], duration)
    width, height = OUTPUT_SIZES.get(timeline.get("aspectRatio") or DEFAULT_ASPECT, OUTPUT_SIZES[DEFAULT_ASPECT])
    muted, volume = _audio_settings(timeline)
    keep_audio = has_audio and not muted

    parts, pads = [], []
    for index, (start, end) in enumerate(segments):
        parts.append(f"[0:v]trim=start={_seconds(start)}:end={_seconds(end)},setpts=PTS-STARTPTS[v{index}]")
        pads.append(f"[v{index}]")
        if keep_audio:
            parts.append(f"[0:a]atrim=start={_seconds(start)}:end={_seconds(end)},asetpts=PTS-STARTPTS[a{index}]")
            pads.append(f"[a{index}]")
    concat_outputs = "[vcat][acat]" if keep_audio else "[vcat]"
    parts.append(f"{''.join(pads)}concat=n={len(segments)}:v=1:a={1 if keep_audio else 0}{concat_outputs}")
    video = (f"[vcat]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
             f"setsar=1,fps=30")
    if subtitles_name:
        video += f",subtitles={subtitles_name}"
    parts.append(f"{video}[vout]")
    if keep_audio:
        parts.append(f"[acat]volume={volume:g}[aout]")

    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(source),
               "-filter_complex", ";".join(parts), "-map", "[vout]"]
    command += ["-map", "[aout]", "-c:a", "aac", "-b:a", "160k"] if keep_audio else ["-an"]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
                "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", "-y", output_name]
    return command


def render_project(source: Path, timeline: dict, duration: float, has_audio: bool, output: Path,
                   on_progress: Callable[[float], None]) -> list[str]:
    segments = normalize_segments(timeline.get("segments") or [], duration)
    total = sum(end - start for start, end in segments)
    width, height = OUTPUT_SIZES.get(timeline.get("aspectRatio") or DEFAULT_ASPECT, OUTPUT_SIZES[DEFAULT_ASPECT])
    warnings = ["overlays_skipped"] if timeline.get("overlays") else []

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Work beside the output so the final move is a same-drive rename: /media is served statically and a
    # cross-drive move would expose a partially written MP4 at its public URL.
    with tempfile.TemporaryDirectory(prefix="clipcraft-render-", dir=output.parent, ignore_cleanup_errors=True) as temp:
        workdir = Path(temp)
        subtitles = None
        captions = timeline.get("captions") or []
        if _caption_events(captions):
            (workdir / SUBTITLES_NAME).write_text(build_ass(captions, width, height), encoding="utf-8")
            subtitles = SUBTITLES_NAME
        command = build_render_command(Path(source).resolve(), timeline, duration, has_audio, OUTPUT_NAME, subtitles)
        _run_ffmpeg(command, workdir, total, on_progress)
        rendered = workdir / OUTPUT_NAME
        if not rendered.is_file() or not rendered.stat().st_size:
            raise RenderError("Render produced no output")
        os.replace(rendered, output)
    return warnings


def _run_ffmpeg(command: list[str], workdir: Path, total: float, on_progress: Callable[[float], None]) -> None:
    # stderr goes to a file so a chatty FFmpeg can never block on a full pipe while we read stdout.
    stderr_path = workdir / "ffmpeg-stderr.log"
    timed_out = threading.Event()
    with stderr_path.open("wb") as stderr_file:
        try:
            process = subprocess.Popen(command, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=stderr_file, text=True, encoding="utf-8", errors="replace")
        except OSError as exc:
            raise RenderError("Render failed; check that ffmpeg is installed") from exc

        def kill_on_timeout() -> None:
            timed_out.set()
            process.kill()

        timer = threading.Timer(RENDER_TIMEOUT_SEC, kill_on_timeout)
        timer.daemon = True
        timer.start()
        try:
            assert process.stdout is not None
            for line in process.stdout:
                key, _, value = line.strip().partition("=")
                if key == "out_time_ms" and total > 0:
                    try:
                        # Despite the name, FFmpeg reports out_time_ms in microseconds.
                        seconds = int(value) / 1_000_000
                    except ValueError:
                        continue
                    on_progress(min(1.0, max(0.0, seconds / total)))
                elif key == "progress" and value == "end":
                    on_progress(1.0)
            returncode = process.wait()
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
            process.wait()
            if process.stdout:
                process.stdout.close()
    if timed_out.is_set():
        raise RenderError("Render timed out")
    if returncode:
        detail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()[-500:]
        raise RenderError(f"Render failed: {detail}" if detail else "Render failed")
