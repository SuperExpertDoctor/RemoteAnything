"""No TensorFlow installation required: encode the public protobuf wire shapes."""

import base64
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import Mock

from test_event_reader import binary, scalar, summary, tensor, Channel
from training import events, rich_data
from training.reader import Reader
from training.media import decode

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def plugin(name, content=b""):
    return binary(9, binary(1, binary(1, name.encode()) + binary(2, content)))


def multi(step, label):
    images = tensor(
        "eval/input", 7, binary(8, b"1") * 2 + binary(8, PNG) + binary(8, PNG)
    ) + plugin("images")
    text = tensor("eval/message", 7, binary(8, label))
    if step == 1:
        text += plugin("text")
    hist = tensor(
        "weights", 2, binary(4, struct.pack("<6d", -1, 0, 1, 0, 1, 3))
    ) + plugin("histograms")
    return summary(step, images, text, hist)


class RichTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "events.out.tfevents.001"

    def test_tf2_text_plugin_remembered_and_images_external(self):
        self.path.write_bytes(scalar(1, 4) + multi(1, "首次".encode()))
        args = {"path": str(self.root)}
        legacy = events.query(args)
        self.assertNotIn("rich", legacy)
        self.assertEqual(legacy["points"]["."]["train/loss"][0][-1], 4)
        first = events.query(dict(args, rich=True))
        rows = {x["tag"]: x["value"] for x in first["rich"]}
        self.assertEqual(rows["eval/message"]["text"], "首次")
        self.assertEqual(rows["weights"]["total"], 4)
        self.assertAlmostEqual(sum(rows["weights"]["bins"]), 1, places=4)
        loc = rows["eval/input/1"]
        self.assertEqual(loc["slot"], 1)
        self.assertNotIn("data", loc)
        self.assertNotIn("iVBOR", json.dumps(first))
        self.assertEqual(
            base64.b64decode(events.query(dict(args, media=loc))["data"]), PNG
        )
        self.assertIn(
            "error", events.query(dict(args, media=dict(loc, file="../outside")))
        )
        with self.path.open("ab") as stream:
            stream.write(multi(2, b"cached plugin"))
        result = events.query(dict(args, state=first["state"], rich=True))
        latest = {x["tag"]: x["value"] for x in result["rich"]}
        self.assertEqual(latest["eval/message"]["text"], "cached plugin")
        self.path.write_bytes(scalar(1, 5) + multi(1, b"replacement"))
        self.assertIn("error", events.query(dict(args, media=loc)))

    def test_pytorch_default_empty_leading_histogram_bin(self):
        # SummaryWriter trims empty outer buckets but keeps one leading limit
        # below the sample minimum. It is the left edge of the first real bin.
        for lo, hi in [(-1.8, 1.9), (0.0, 0.0), (1.2, 2.5)]:
            hist = binary(1, b"grad") + binary(
                5,
                b"\x09"
                + struct.pack("<d", lo)
                + b"\x11"
                + struct.pack("<d", hi)
                + binary(6, struct.pack("<ddd", lo - 0.2, (lo + hi) / 2, hi + 0.1))
                + binary(7, struct.pack("<ddd", 0, 4, 3)),
            )
            self.path.write_bytes(summary(230, hist))
            data = events.query({"path": str(self.root), "rich": True})
            self.assertEqual(len(data["rich"]), 1)
            value = data["rich"][0]["value"]
            self.assertEqual(value["total"], 7)
            self.assertAlmostEqual(sum(value["bins"]), 1, places=4)
            self.assertTrue(all(lo <= q <= hi for q in value["q"]))

    def test_legacy_and_hparams_over_the_actual_ssh_payload(self):
        image = binary(1, b"test") + binary(4, binary(4, PNG))
        histo = binary(1, b"grad") + binary(
            5,
            b"\x09"
            + struct.pack("<d", -1)
            + b"\x11"
            + struct.pack("<d", 1)
            + binary(6, struct.pack("<dd", 0, 1))
            + binary(7, struct.pack("<dd", 1, 1)),
        )
        params = binary(
            3,
            binary(1, binary(1, b"lr") + binary(2, b"\x11" + struct.pack("<d", 0.001))),
        )
        hp = binary(1, b"_hparams_/session_start_info") + plugin("hparams", params)
        self.path.write_bytes(summary(1, image, histo, hp))
        transport = Mock()
        transport.open_session.side_effect = lambda **kw: Channel()
        reader = Reader(self.root, mode="remote")
        reader.read(transport)
        values = {x["type"]: x["value"] for x in reader.rich}
        self.assertEqual(values["hparams"], {"lr": 0.001})
        self.assertEqual(values["histogram"]["total"], 2)
        raw = reader.media(transport, values["image"])
        self.assertEqual(raw, PNG)
        item = decode(raw, "png", threading.Event())
        self.assertEqual(item.frames[0].width(), 1)

    def test_late_session_metadata_keeps_earlier_metric_values_causal(self):
        rows = [
            dict(
                run="r",
                tag="hparams",
                step=20000,
                wall=10,
                type="hparams",
                value={"lr": 0.003, "seed": 34},
            ),
            dict(
                run="r",
                tag="note",
                step=20000,
                wall=10,
                type="text",
                value={"text": "final"},
            ),
        ]
        series = rich_data.merge({}, rows)
        hp = series["r", rich_data.tag_key("hparams", "hparams")]
        text = series["r", rich_data.tag_key("note", "text")]
        self.assertEqual(rich_data.at(hp, 14850)[2]["payload"], rows[0]["value"])
        self.assertIsNone(rich_data.at(text, 14850))
        scalar = [(14800, 9, 0.1), (20000, 10, 0.9)]
        self.assertEqual(rich_data.at(scalar, 14850)[2], 0.1)
        self.assertIsNone(rich_data.at(scalar, 14000))

    def test_rich_bounds_resets_and_before_sample(self):
        rows = [
            dict(
                run="run",
                tag="notes",
                step=i,
                wall=10,
                type="text",
                value=dict(text=str(i)),
            )
            for i in range(450)
        ]
        values = rich_data.merge({}, rows + [None, {}, dict(rows[0], step="wrong")])
        key = "run", rich_data.tag_key("notes", "text")
        self.assertEqual(len(values[key]), 192)
        self.assertIsNone(rich_data.at(values[key], 0))
        self.assertEqual(rich_data.at(values[key], 403.5)[0], 403)
        self.assertEqual(rich_data.merge({}, rich_data.flatten(values)), values)
        cut = rich_data.merge(values, [], purges={"run": {"*": 405}})
        self.assertEqual(cut[key][-1][0], 404)
        self.assertFalse(rich_data.merge(cut, [], resets={"run"}))
        many = rich_data.merge(
            {},
            [dict(rows[0], tag=str(i), value={"text": "a" * 8192}) for i in range(400)],
        )
        self.assertLessEqual(len(json.dumps(rich_data.flatten(many))), 1400 * 1024)
        self.assertLessEqual(len(many), 256)


if __name__ == "__main__":
    unittest.main()
