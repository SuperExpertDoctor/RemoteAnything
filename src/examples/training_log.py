"""Write three small TensorBoard runs for the RemoteAnything guide.

In an environment with torch, tensorboard, numpy and Pillow installed:
    python training_log.py ./demo/tf-logs
    tensorboard --logdir ./demo/tf-logs --host 127.0.0.1

Each run has its own directory. This example will not overwrite existing logs.
"""

import argparse
import io
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from tensorboard.compat.proto.summary_pb2 import Summary
from torch.utils.tensorboard import SummaryWriter


def episode(phase):
    """A short animated image, readable in TensorBoard's Images panel."""
    frames = []
    width, height = 360, 196
    for frame in range(24):
        canvas = Image.new("RGB", (width, height), "#122338")
        draw = ImageDraw.Draw(canvas)
        for x in range(0, width, 18):
            draw.line((x, 0, x, height), fill="#1c334c")
        for y in range(0, height, 18):
            draw.line((0, y, width, y), fill="#1c334c")
        for x, y, w, h in ((84, 52, 40, 35), (178, 115, 42, 45), (257, 32, 24, 40)):
            draw.rounded_rectangle(
                [x, y, x + w, y + h], 4, fill="#446284", outline="#7393af"
            )
        for i, color in enumerate(("#03cbc0", "#9b88ff", "#efa429", "#2ac6f7")):
            trail = []
            for k in range(frame + 1):
                t = k / 23
                x = 30 + 295 * t
                y = 47 * i + 29 + 18 * math.sin(9 * t + i + phase)
                trail.append((x, y))
            if frame:
                draw.line(trail, fill=color, width=3)
            draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=color, outline="white")
        frames.append(canvas)
    buf = io.BytesIO()
    frames[0].save(
        buf, "GIF", save_all=True, append_images=frames[1:], duration=100, loop=0
    )
    image = Summary.Image(
        width=width, height=height, colorspace=3, encoded_image_string=buf.getvalue()
    )
    return Summary(
        value=[Summary.Value(tag="collect/rollout/episode_replay", image=image)]
    )


def training_run(directory, index, learning_rate, batch_size):
    seed = 510 + index
    rng = np.random.default_rng(seed)
    with SummaryWriter(str(directory)) as writer:
        # Keep tag names and object keys stable across runs for field comparison.
        parameters = {
            "policy": "PPO",
            "optimizer": {"name": "AdamW", "lr": learning_rate},
            "training": {"batch_size": batch_size, "seed": seed, "gamma": 0.99 - index * 0.01},
        }
        writer.add_text("config/train", json.dumps(parameters, ensure_ascii=False), 0)
        for i in range(201):
            step = i * 100
            score = (
                (97 - 12 * index) * (1 - math.exp(-i * 0.017))
                + math.sin(i * 0.17)
                + rng.normal(0, 1.21)
            )
            loss = 1.5 * math.exp(-i * 0.028) + rng.random() * 0.09
            writer.add_scalar("collect/rollout/env_return", score, step)
            writer.add_scalar("collect/rollout/total_return", score * 2.2, step)
            writer.add_scalar("train/actor/loss", loss, step)
            if i % 10 == 0:
                gradients = rng.normal(0.012 * index, 0.1 / (1 + 0.013 * i), 4096)
                writer.add_histogram("train/actor/gradients", gradients, step, bins=32)
            if i % 40 == 0:
                y, x = np.mgrid[0:160, 0:220]
                a = np.exp(-((x - 125 - index * 24) ** 2 + (y - 75) ** 2) / 1800)
                a += np.exp(-((x - 50 - index * 13) ** 2 + (y - 118) ** 2) / 620)
                a = np.clip(a * 0.86 + rng.random(a.shape) * 0.15, 0, 1)
                rgb = np.stack((a * 3 - 1.4, a * 2 - 0.2, 0.23 + a * 2 - (a > 0.65)))
                writer.add_image("eval/visitation_map", np.clip(rgb, 0, 1), step)
                writer.file_writer.add_summary(episode(index * 0.65 + i * 0.0035), step)
                writer.add_text(
                    "eval/notes", f"Step {step} · score {score:.2f} · seed {seed}", step
                )
                writer.add_text(
                    "eval/results",
                    json.dumps(
                        [
                            {"metric": "env_return", "value": round(float(score), 4)},
                            {"metric": "actor_loss", "value": round(float(loss), 4)},
                        ]
                    ),
                    step,
                )
                writer.flush()
        wave = np.sin(np.arange(16000) * (0.1 + 0.01 * index)) * 0.3
        writer.add_audio("eval/wave", wave, step, sample_rate=16000)
        # Keep hparams and their metric in the same run as the trajectory.
        writer.add_hparams(
            {
                "learning_rate": learning_rate,
                "batch_size": batch_size,
                "gamma": 0.99 - index * 0.01,
                "seed": seed,
                "policy": "PPO",
            },
            {"eval/final_return": float(score)},
            run_name=".",
            global_step=step,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logdir", type=Path, nargs="?", default=Path("demo/tf-logs"))
    args = parser.parse_args()
    root = args.logdir.expanduser().resolve()
    experiments = [
        ("HTARMARL", 0.003, 128),
        ("Baseline", 0.0003, 64),
        ("Ablation", 0.001, 32),
    ]
    if any((root / name).exists() for name, _, _ in experiments):
        parser.error("A run already exists. Choose a new log directory.")
    for index, (name, rate, size) in enumerate(experiments):
        directory = root / name
        directory.mkdir(parents=True, exist_ok=False)
        training_run(directory, index, rate, size)
    print(f"TensorBoard log directory: {root}")


if __name__ == "__main__":
    main()
