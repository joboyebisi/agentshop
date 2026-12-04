"""Combine recorded scenes and narration into video/out/agentshop-demo.mp4 (1080p, H.264 + AAC)."""
import json
import subprocess
from pathlib import Path

import imageio_ffmpeg

HERE = Path(__file__).parent
OUT = HERE / "out"
ff = imageio_ffmpeg.get_ffmpeg_exe()
dur = json.loads((OUT / "durations.json").read_text())
parts = []
for sid, d in dur.items():
    L = round(d + 1.2, 2)
    lead = (OUT / f"{sid}.lead").read_text().strip()
    vf = (f"[0:v]tpad=stop_mode=clone:stop_duration=4,trim=0:{L},setpts=PTS-STARTPTS,fps=30,format=yuv420p,"
          f"fade=t=in:st=0:d=0.45,fade=t=out:st={L - 0.45}:d=0.45[v];"
          f"[1:a]aresample=48000,adelay=550:all=1,apad,atrim=0:{L},afade=t=out:st={L - 0.25}:d=0.25[a]")
    part = OUT / f"part_{sid}.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-ss", lead, "-i", str(OUT / f"{sid}.webm"), "-i", str(OUT / f"{sid}.mp3"),
                    "-filter_complex", vf, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                    "-c:a", "aac", "-b:a", "160k", "-ac", "2", str(part)], check=True)
    parts.append(part)
    print(sid, L)
lst = OUT / "parts.txt"
lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
final = OUT / "agentshop-demo.mp4"
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(final)], check=True)
info = subprocess.run([ff, "-i", str(final)], capture_output=True, text=True).stderr
print("final", final, info.split("Duration: ")[1].split(",")[0])
