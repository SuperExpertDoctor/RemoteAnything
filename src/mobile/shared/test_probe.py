from probe import snapshot

first = snapshot()
second = snapshot()
assert first["counters"][0] < second["counters"][0]
assert first["counters"][1] <= second["counters"][1]
assert len(second["counters"]) == 5
assert 0 < second["memory"][0] <= second["memory"][1]
assert second["disks"][0][0] == "/"
assert all(len(gpu) == 6 for gpu in second["gpu"])
