"""Narration with Amazon Polly's generative British voice (Amy). Writes video/out/<id>.mp3 and durations.json."""
import json
import subprocess
from pathlib import Path

import boto3
import imageio_ffmpeg

HERE = Path(__file__).parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
polly = boto3.Session(profile_name="wanderwrap", region_name="eu-central-1").client("polly")
ff = imageio_ffmpeg.get_ffmpeg_exe()
durations = {}
for s in json.loads((HERE / "script.json").read_text(encoding="utf-8")):
    r = polly.synthesize_speech(Engine="generative", VoiceId="Amy", OutputFormat="mp3", SampleRate="24000", Text=s["text"])
    p = OUT / f"{s['id']}.mp3"
    p.write_bytes(r["AudioStream"].read())
    info = subprocess.run([ff, "-i", str(p)], capture_output=True, text=True).stderr
    h, m, sec = info.split("Duration: ")[1].split(",")[0].split(":")
    durations[s["id"]] = round(int(h) * 3600 + int(m) * 60 + float(sec), 2)
    print(s["id"], durations[s["id"]])
(OUT / "durations.json").write_text(json.dumps(durations))
print("total", round(sum(durations.values()), 1))
