"""Tests for common.py, logfmt.py, post_zone_records.py and cardio_minutes.py — run: npm run test:py"""
import csv
import json
import os
import shutil
import subprocess
import sys
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import common as C  # noqa: E402
import logfmt as L  # noqa: E402
import post_zone_records as P  # noqa: E402
import cardio_minutes as CM  # noqa: E402


class Common(unittest.TestCase):
    def test_tokens_format(self):
        self.assertEqual(C.tokens_format(""), "none")
        self.assertEqual(C.tokens_format("  "), "none")
        self.assertEqual(C.tokens_format("H4sIAAAA..."), "tarball")
        self.assertEqual(C.tokens_format("eyJvYXV0aDEi..."), "blob")
        self.assertEqual(C.tokens_format('{"di_token": "x"}'), "json")

    def test_old_token_formats_are_rejected_with_instructions(self):
        for old in ("H4sIAAAA", "eyJvYXV0aDEi"):
            os.environ["GARMIN_TOKENS"] = old
            try:
                with self.assertRaises(SystemExit) as cm:
                    C.garmin_client()
                self.assertEqual(cm.exception.code, 3)
            except ImportError:
                self.skipTest("garminconnect not installed")
            finally:
                os.environ.pop("GARMIN_TOKENS", None)

    def test_local_tz_env(self):
        os.environ["GARMIN_TZ"] = "America/Los_Angeles"
        self.assertEqual(str(C.local_tz()), "America/Los_Angeles")
        os.environ["GARMIN_TZ"] = "Not/AZone"
        self.assertEqual(str(C.local_tz()), C.DEFAULT_TZ)
        os.environ.pop("GARMIN_TZ")
        self.assertEqual(str(C.local_tz()), C.DEFAULT_TZ)

    def test_num(self):
        self.assertEqual(C.num(None), "")
        self.assertEqual(C.num(5.0), "5")
        self.assertEqual(C.num(5.25), "5.25")
        self.assertEqual(C.num(5.256, 1), "5.3")
        self.assertEqual(C.num(27468.4, 0), "27468")
        self.assertEqual(C.num("x"), "")


SAMPLE_LOG = [
    {"id": "a1", "date": "2026-11-05", "time": "10:00:00", "gym_id": "generic", "gym": "Home, Inc", "room": "R", "machine_id": "push-ups",
     "machine": 'Push "Ups"', "variant": ["incline", "wide"], "set": 1, "reps": 30, "notes": "line\nbreak, comma", "garmin_id": "123456789"},
    {"id": "a2", "date": "2026-11-04", "time": "", "gym": "G — gym ✓", "room": "R", "machine_id": "m1", "machine": "M", "variant": [], "set": 2,
     "weight_lb": -50, "reps": 10, "zone1_sec": 1359, "future_field": {"x": [1.0, 2.5]}},
    {"id": "a3", "date": "2026-11-03", "time": "07:00:00", "machine_id": "walk", "machine": "Walk", "set": 1, "duration_sec": 2400.0,
     "distance_mi": 2.1, "speed_mph": 3.25, "hr_avg_bpm": 110, "garmin_id": "24609293314"},
    {"id": "a4", "date": "2026-11-02", "time": "10:31:00", "machine_id": "jog", "machine": "Jog", "set": 1, "duration_sec": 1707,
     "distance_mi": 2.07, "hr_avg_bpm": 129, "garmin_id": "24000000077", "notes": "x",
     "zone1_min": 1.73, "zone2_min": 19.72, "zone3_min": 5, "zone4_min": 1, "zone5_min": 1},
]


class LogFormatContract(unittest.TestCase):
    """The Python writers must match lib/log.js byte for byte."""

    def test_header_matches_the_app(self):
        self.assertEqual(L.LOG_COLUMNS[-1], "notes")
        self.assertEqual(len(L.LOG_COLUMNS), len(set(L.LOG_COLUMNS)))

    def test_csv_rows(self):
        got = L.to_csv(SAMPLE_LOG).split("\n")
        self.assertEqual(got[1], 'a1,2026-11-05,10:00:00,generic,"Home, Inc",,R,push-ups,"Push ""Ups""",incline; wide,1,,30,,,,,,,,123456789,,,,,,"line')
        self.assertEqual(got[2], 'break, comma"')
        self.assertTrue(got[3].startswith("a2,2026-11-04,,,G — gym ✓,,R,m1,M,,2,-50,10,"))
        self.assertTrue(got[3].endswith(",22.65,,,,,"))   # zone1_sec 1359 (rows before 0.2.1) → 22.65 min
        self.assertIn(",2400,40,2.1,3.25,", got[4])        # duration_sec, then duration_min
        self.assertEqual(got[5], "a4,2026-11-02,10:31:00,,,,,jog,Jog,,1,,,1707,28.45,2.07,,,,129,24000000077,1.73,19.72,5,1,1,x")
        self.assertEqual(got[-1], "")

    def test_json_whole_floats_written_as_ints(self):
        self.assertIn('"duration_sec": 2400,', L.to_json(SAMPLE_LOG))
        self.assertTrue(L.to_json([]) == "[]\n")

    def test_identical_to_javascript(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        script = ("import('./lib/log.js').then(m => { const log = JSON.parse(process.argv[1]);"
                  " process.stdout.write(JSON.stringify({ csv: m.logToCSV(log), json: m.logToJSON(log) })); })")
        js = subprocess.run(["node", "-e", script, "--", json.dumps(SAMPLE_LOG)], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(js.returncode, 0, js.stderr)
        out = json.loads(js.stdout)
        self.assertEqual(out["csv"], L.to_csv(SAMPLE_LOG))
        self.assertEqual(out["json"], L.to_json(SAMPLE_LOG))

    def test_minutes_round_like_javascript(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        secs = list(range(0, 20001)) + [0.5, 1.5, 59.7, 104.4, 1706.6]
        script = ("const v = JSON.parse(process.argv[1]); import('./lib/log.js').then(m =>"
                  " process.stdout.write(JSON.stringify(v.map(m.minFromSec))))")
        js = subprocess.run(["node", "-e", script, "--", json.dumps(secs)], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(js.returncode, 0, js.stderr)
        self.assertEqual(json.loads(js.stdout), [L.min_from_sec(x) for x in secs])
        self.assertEqual(L.min_from_sec(104), 1.73)
        self.assertIsNone(L.min_from_sec(""))

    def test_new_id_shape(self):
        a, b = L.new_id(), L.new_id()
        self.assertTrue(a.startswith("e") and a != b)


def M(minute, hr, sec=60, aid="24000000001", atype="walking"):
    return {"date": minute[:10], "activity_id": aid, "activity_type": atype, "minute": minute, "hr_avg_bpm": str(hr), "covered_sec": str(sec)}


class Posting(unittest.TestCase):
    def test_garmin_id_of(self):
        self.assertEqual(P.garmin_id_of({"garmin_id": 24609293314}), "24609293314")
        self.assertEqual(P.garmin_id_of({"notes": "Walk (Garmin 24609293314; 2.1 mi)."}), "24609293314")
        self.assertIsNone(P.garmin_id_of({"notes": "nothing"}))

    def test_compute_zones_in_seconds(self):
        mins = [M("2026-11-05 07:00", 100), M("2026-11-05 07:01", 120), M("2026-11-05 07:02", 140), M("2026-11-05 07:03", 160, sec=5)]
        zones, duration, mx = P.compute_zones(mins, 46, 168)  # floors 107/119.2/131.4/143.6/155.8
        self.assertEqual(duration, 185)
        self.assertEqual(zones, [60, 60, 60, 0, 0])
        self.assertEqual(mx, 140)

    def test_posts_outdoor_in_version_2_and_skips_logged_and_indoor(self):
        cardio = [M("2026-11-05 07:00", 110), M("2026-11-05 07:01", 112),
                  M("2026-11-04 07:00", 110, aid="24000000002"),
                  M("2026-11-03 07:00", 130, aid="24000000003", atype="indoor_cycling")]
        log = [{"date": "2026-11-04", "time": "07:00:00", "machine_id": "walk", "duration_sec": 120, "garmin_id": "24000000002"}]
        meta = {"24000000001": {"activity_id": "24000000001", "distance_mi": 0.1, "hr_avg_bpm": 111, "name": "Park Walking"}}
        posted, skipped = P.plan_entries(cardio, log, meta, {}, 46, 168)
        self.assertEqual([p[0] for p in posted], ["24000000001"])
        e = posted[0][2]
        self.assertEqual(e["garmin_id"], "24000000001")
        self.assertEqual((e["gym_id"], e["room_id"], e["machine_id"]), ("generic", "outdoor-activities", "walk"))
        self.assertEqual((e["date"], e["time"]), ("2026-11-05", "07:00:00"))
        self.assertEqual((e["duration_sec"], e["distance_mi"], e["hr_avg_bpm"]), (120, 0.1, 111))
        self.assertEqual(e["variant"], [])
        self.assertEqual(e["zone1_min"], 2)          # 110 and 112 bpm are both zone 1 (floor 107); stored in minutes
        self.assertNotIn("zone2_min", e)             # zones with no time are left out
        self.assertFalse(any(k.endswith("_sec") and k.startswith("zone") for k in e))
        self.assertTrue(e["id"].startswith("e"))
        self.assertIn("Garmin 24000000001", e["notes"])
        self.assertTrue(e["notes"].startswith("Park walk"))
        for k in e:
            self.assertIn(k, L.LOG_COLUMNS)
        self.assertEqual([s[0] for s in skipped], ["24000000003"])
        self.assertIn("mapping", skipped[0][2])

    def test_mapping_by_type_and_duplicate_detection(self):
        cardio = [M("2026-11-03 07:00", 130, aid="24000000003", atype="indoor_cycling"), M("2026-11-03 07:01", 131, aid="24000000003", atype="indoor_cycling")]
        mapping = {"indoor_cycling": {"machine_id": "m1", "machine": "Bike", "gym": "Home", "room": "Garage", "gym_id": "home", "room_id": "garage"}}
        posted, _ = P.plan_entries(cardio, [], {}, mapping, 46, 168)
        self.assertEqual((posted[0][2]["machine_id"], posted[0][2]["gym_id"]), ("m1", "home"))
        # a hand-logged timed entry overlapping the window -> skipped for review
        log = [{"date": "2026-11-03", "time": "07:01:00", "machine_id": "x", "duration_sec": 1800, "machine": "Bike"}]
        posted, skipped = P.plan_entries(cardio, log, {}, mapping, 46, 168)
        self.assertEqual(posted, [])
        self.assertIn("duplicate", skipped[0][2])
        posted, _ = P.plan_entries(cardio, log, {}, mapping, 46, 168, allow_dupes=True)
        self.assertEqual(len(posted), 1)

    def test_an_activity_moved_to_another_machine_is_not_posted_again(self):
        # the app's per-activity Move (0.4.1) changes only gym/room/machine/set; garmin_id stays
        cardio = [M("2026-11-05 20:49", 110, aid="24000000013"), M("2026-11-05 20:50", 110, aid="24000000013"),
                  M("2026-11-05 11:50", 110, aid="24000000011")]
        log = [{"id": "w3", "date": "2026-11-05", "time": "20:49:00", "gym_id": "eg", "room_id": "out", "machine_id": "course",
                "machine": "Park Loop", "set": 1, "duration_sec": 120, "garmin_id": "24000000013"},
               {"id": "w1", "date": "2026-11-05", "time": "11:50:00", "gym_id": "generic", "machine_id": "walk", "set": 1, "garmin_id": "24000000011"}]
        posted, skipped = P.plan_entries(cardio, log, {}, {}, 46, 168, gyms=GYMS)
        self.assertEqual((posted, skipped), ([], []))
        # and a moved Garmin row is never taken for a hand-logged duplicate of another activity
        cardio.append(M("2026-11-05 20:50", 110, aid="24000000014"))
        posted, _ = P.plan_entries(cardio, log, {}, {}, 46, 168, gyms=GYMS)
        self.assertEqual([p[0] for p in posted], ["24000000014"])

    def test_another_garmin_activity_is_not_a_manual_duplicate(self):
        cardio = [M("2026-11-03 07:00", 110, aid="24000000005"), M("2026-11-03 07:01", 110, aid="24000000005")]
        log = [{"date": "2026-11-03", "time": "06:50:00", "machine_id": "walk", "duration_sec": 900, "garmin_id": "24000000004"}]
        posted, _ = P.plan_entries(cardio, log, {}, {}, 46, 168)
        self.assertEqual(len(posted), 1)

    def test_insertion_index_by_time(self):
        entries = [{"date": "2026-11-05", "time": "09:00:00"}, {"date": "2026-11-05", "time": "11:00:00"}, {"date": "2026-11-03", "time": "09:00:00"}]
        self.assertEqual(P.insertion_index(entries, {"date": "2026-11-05", "time": "10:00:00"}), 1)
        self.assertEqual(P.insertion_index(entries, {"date": "2026-11-04", "time": "10:00:00"}), 2)
        self.assertEqual(P.insertion_index(entries, {"date": "2026-11-06", "time": "10:00:00"}), 0)
        self.assertEqual(P.insertion_index(entries, {"date": "2026-01-01", "time": "10:00:00"}), 3)


GYMS = [
    {"id": "generic", "name": "Common Machines", "rooms": [
        {"id": "outdoor-activities", "name": "Outdoor Activities", "machines": [{"id": "walk", "name": "Walk"}, {"id": "swim", "name": "Swim"}]},
        {"id": "bodyweight-no-equipment", "name": "Bodyweight", "machines": [{"id": "meditation", "name": "Meditation", "log_type": "time"},
            {"id": "elbow-planks", "name": "Elbow Planks", "log_type": "time"}]},
        {"id": "cardio", "name": "Cardio", "machines": [{"id": "treadmill", "name": "Treadmill", "log_type": "pace"}, {"id": "elliptical", "name": "Elliptical"},
            {"id": "stationary-bike-upright", "name": "Stationary Bike (Upright)"}, {"id": "other-cardio", "name": "Other Cardio"}]}]},
    {"id": "eg", "name": "Example Gym", "rooms": [
        {"id": "w", "name": "Weights", "machines": [{"id": "r02", "name": "Seated Row"}]},
        {"id": "c", "name": "Cardio Deck", "machines": [{"id": "m1", "name": "Treadmill", "log_type": "pace"}, {"id": "m2", "name": "Elliptical Cross Trainer"},
            {"id": "m3", "name": "Peloton", "hidden": True}]}]},
    {"id": "hotel", "name": "Hotel Gym", "rooms": [{"id": "x", "name": "Gym", "machines": [{"id": "h1", "name": "Treadmill"}]}]},
]


def A(atype, aid="24000000009", day="2026-11-05", hh="07"):
    return [M(f"{day} {hh}:00", 120, aid=aid, atype=atype), M(f"{day} {hh}:01", 121, aid=aid, atype=atype)]


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


class IndoorRouting(unittest.TestCase):
    def post(self, cardio, log=(), mapping=None):
        posted, skipped = P.plan_entries(cardio, list(log), {}, mapping or {}, 46, 168, gyms=GYMS)
        return (posted[0][2] if posted else None), skipped

    def test_guess_the_gym_from_the_same_day(self):
        log = [{"date": "2026-11-05", "time": "06:30:00", "gym_id": "eg", "machine_id": "r02", "reps": 10}]
        e, _ = self.post(A("treadmill_running"), log)
        self.assertEqual((e["gym_id"], e["room_id"], e["machine_id"], e["machine"]), ("eg", "c", "m1", "Treadmill"))
        self.assertIn("Gym guessed", e["notes"])
        e, _ = self.post(A("elliptical"), log)
        self.assertEqual(e["machine_id"], "m2")                          # "Elliptical Cross Trainer" matches by name

    def test_nearest_gym_in_time_wins(self):
        log = [{"date": "2026-11-05", "time": "06:50:00", "gym_id": "hotel", "machine_id": "x", "reps": 5},
               {"date": "2026-11-05", "time": "18:00:00", "gym_id": "eg", "machine_id": "r02", "reps": 10}]
        e, _ = self.post(A("treadmill_running"), log)
        self.assertEqual(e["gym_id"], "hotel")

    def test_no_session_that_day_or_no_matching_machine_goes_to_common_machines(self):
        e, _ = self.post(A("treadmill_running"))
        self.assertEqual((e["gym_id"], e["machine_id"]), ("generic", "treadmill"))
        self.assertIn("Posted to Common Machines", e["notes"])
        log = [{"date": "2026-11-05", "time": "06:30:00", "gym_id": "eg", "machine_id": "r02", "reps": 10}]
        e, _ = self.post(A("indoor_cycling"), log)                       # Example Gym's Peloton is hidden
        self.assertEqual((e["gym_id"], e["machine_id"]), ("generic", "stationary-bike-upright"))

    def test_other_days_and_garmin_rows_do_not_count_for_the_guess(self):
        log = [{"date": "2026-11-04", "time": "07:00:00", "gym_id": "eg", "machine_id": "r02", "reps": 10},
               {"date": "2026-11-05", "time": "06:00:00", "gym_id": "eg", "machine_id": "m1", "duration_sec": 600, "garmin_id": "1"}]
        e, _ = self.post(A("treadmill_running"), log)
        self.assertEqual(e["gym_id"], "generic")

    def test_indoor_cardio_hiit_and_unknown_types_go_to_other_cardio(self):
        for t in ("indoor_cardio", "hiit", "multi_sport", "something_new"):
            e, skipped = self.post(A(t))
            self.assertEqual((e["gym_id"], e["machine_id"]), ("generic", "other-cardio"), t)
            self.assertIn("Other Cardio", e["notes"])

    def test_history_picks_the_machine_and_the_gym(self):
        gyms = [GYMS[0], {"id": "eg", "name": "Example Gym", "rooms": [{"id": "c", "name": "Cardio", "machines": [
            {"id": "rb", "name": "Recumbent Stationary Bike"}, {"id": "pel", "name": "Peloton"}, {"id": "t", "name": "Treadmill"}, {"id": "w", "name": "Row Machine"}]}]}]
        # name order: Peloton beats the recumbent bike when there is no history
        log = [{"date": "2026-11-05", "time": "06:30:00", "gym_id": "eg", "machine_id": "w", "reps": 10}]
        posted, _ = P.plan_entries(A("indoor_cycling"), log, {}, {}, 46, 168, gyms=gyms)
        self.assertEqual(posted[0][2]["machine_id"], "pel")
        # no session that day: the last treadmill activity's place is used
        cardio = A("treadmill_running", aid="24000000001", day="2026-11-01") + A("treadmill_running", aid="24000000002", day="2026-11-05")
        log = [{"date": "2026-11-01", "time": "07:00:00", "gym_id": "eg", "machine_id": "t", "duration_sec": 1800, "garmin_id": "24000000001"}]
        posted, _ = P.plan_entries(cardio, log, {}, {}, 46, 168, gyms=gyms)
        e = posted[0][2]
        self.assertEqual((e["gym_id"], e["machine_id"]), ("eg", "t"))
        self.assertIn("last session of this kind", e["notes"])

    def test_strength_training_is_never_posted(self):
        e, skipped = self.post(A("strength_training"))
        self.assertIsNone(e)
        self.assertIn("strength", skipped[0][2])

    def test_mapping_still_wins(self):
        mapping = {"other": {"machine_id": "jog1", "machine": "Jog", "gym": "Common Machines", "room": "Outdoor Activities", "gym_id": "generic", "room_id": "outdoor-activities"}}
        e, _ = self.post(A("other"), mapping=mapping)
        self.assertEqual(e["machine_id"], "jog1")
        self.assertNotIn("move it", e["notes"])

    def test_note_does_not_repeat_the_word(self):
        z = [60, 0, 0, 0, 0]
        n = P.build_note({"name": "Park Loop Jog"}, "24000000077", "jog", 2.07, 62, z, 120, 46, 168)
        self.assertTrue(n.startswith("Park Loop Jog (Garmin 24000000077; 2.07 mi; +62 ft)."), n)
        n = P.build_note({"name": "Park Walking"}, "1", "walk", None, None, z, 100, 46, 168)
        self.assertTrue(n.startswith("Park walk (Garmin 1)."), n)
        n = P.build_note({"name": "Joggers Loop"}, "1", "jog", None, None, z, 100, 46, 168)
        self.assertTrue(n.startswith("Joggers Loop jog ("), n)
        n = P.build_note(None, "1", "jog", None, None, z, 100, 46, 168)
        self.assertTrue(n.startswith("Jog (Garmin 1)."), n)

    def test_swims_post_outdoors(self):
        e, _ = self.post(A("lap_swimming"))
        self.assertEqual(e["machine_id"], "swim")

    def test_hand_logged_duplicate_still_held_back(self):
        log = [{"date": "2026-11-05", "time": "07:01:00", "gym_id": "eg", "machine_id": "m1", "machine": "Treadmill", "duration_sec": 1800}]
        e, skipped = self.post(A("treadmill_running"), log)
        self.assertIsNone(e)
        self.assertIn("duplicate", skipped[0][2])

    def test_load_gyms_reads_the_equipment_folder(self):
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "generic")); os.makedirs(os.path.join(d, "my-gyms", "eg")); os.makedirs(os.path.join(d, "my-gyms", "old"))
        write_json(os.path.join(d, "generic", "gym.json"), GYMS[0])
        write_json(os.path.join(d, "generic.local.json"), {"hidden": ["swim"], "machines": [{"room_id": "outdoor-activities", "id": "jog1", "name": "Jog"}]})
        write_json(os.path.join(d, "my-gyms", "eg", "gym.json"), GYMS[1])
        write_json(os.path.join(d, "my-gyms", "old", "gym.json"), {**GYMS[2], "id": "old", "removed": True})
        gyms = P.load_gyms(d)
        self.assertEqual([g["id"] for g in gyms], ["generic", "eg"])
        self.assertIsNotNone(P.find_machine(gyms, "generic", machine_id="jog1"))
        self.assertIsNone(P.find_machine(gyms, "generic", machine_id="swim"))   # hidden


MONTH_SAMPLE = [
    {"id": "a", "date": "2026-11-04", "time": "07:30:00", "variant": ["incline", "wide"], "set": 1, "weight_lb": -85, "reps": 10,
     "distance_mi": 1.9, "zone2_min": 1.73, "notes": "Bodyweight — \"ok\", ✓\ttab\nline 2", "garmin_id": None},
    {"id": "b", "date": "2026-10-31", "set": 1, "duration_sec": 1800.0, "speed_mph": 3.3},
    {"id": "c", "date": "2026-11-05", "set": 2, "reps": 0},
    {"id": "d", "date": "2026-11-05", "set": 1, "reps": 3},
]


def jog(aid="24000000020", day="2026-11-15", start="11:36", end="12:15", atype="other"):
    t0, t1 = datetime.strptime(f"{day} {start}", "%Y-%m-%d %H:%M"), datetime.strptime(f"{day} {end}", "%Y-%m-%d %H:%M")
    out = []
    while t0 <= t1:
        out.append(M(t0.strftime("%Y-%m-%d %H:%M"), 125, aid=aid, atype=atype))
        t0 += P.timedelta(minutes=1)
    return out


def hand(time, machine_id, gym_id="generic", day="2026-11-15", **fields):
    return {"date": day, "time": time, "gym_id": gym_id, "machine_id": machine_id, "machine": machine_id.replace("-", " ").title(), **fields}


class PossibleDuplicates(unittest.TestCase):
    """Only hand-logged cardio that really overlaps the activity in time holds it back."""
    def run_plan(self, cardio, log, **kw):
        return P.plan_entries(cardio, log, {}, {}, 46, 168, gyms=GYMS, **kw)

    def test_meditation_just_after_a_jog_does_not_block_it(self):
        # the reported case: jog 11:36-12:15, Meditation (60 s, nothing else) logged at 12:19:51
        log = [hand("12:19:51", "meditation", duration_sec=60)]
        posted, skipped = self.run_plan(jog(), log)
        self.assertEqual([p[0] for p in posted], ["24000000020"], skipped)
        # also on timing alone, when the machine is unknown (gyms not loaded)
        posted, skipped = P.plan_entries(jog(atype="running"), log, {}, {}, 46, 168)
        self.assertEqual((len(posted), skipped), (1, []))

    def test_cardio_logged_15_minutes_after_does_not_block(self):
        log = [hand("12:31:00", "treadmill", duration_sec=1200, distance_mi=1.5)]
        posted, skipped = self.run_plan(jog(), log)
        self.assertEqual(len(posted), 1, skipped)

    def test_overlapping_hand_logged_cardio_is_held_back(self):
        for e in (hand("11:40:00", "treadmill", duration_sec=1800),                 # pace machine, duration only
                  hand("11:30:00", "seated-row", gym_id="eg", duration_sec=600, speed_mph=3),  # speed makes it cardio
                  hand("12:17:00", "treadmill", duration_sec=600),                 # starts 1 min after the end: within tolerance
                  hand("11:00:00", "treadmill", duration_sec=2040)):                # ends 11:34, the watch started 2 min late
            posted, skipped = self.run_plan(jog(), [e])
            self.assertEqual(posted, [], e)
            self.assertEqual(skipped[0][0], "24000000020")
            self.assertIn("possible manual duplicate", skipped[0][2])
            self.assertIn("--post-possible-duplicates or --activity-ids", skipped[0][2])

    def test_cardio_beyond_the_tolerance_does_not_block(self):
        for e in (hand("12:20:00", "treadmill", duration_sec=600), hand("10:30:00", "treadmill", duration_sec=3600)):  # 4 min after / 6 min before
            posted, skipped = self.run_plan(jog(), [e])
            self.assertEqual(len(posted), 1, (e, skipped))

    def test_timed_strength_and_sets_during_the_activity_do_not_block(self):
        log = [hand("11:50:00", "elbow-planks", duration_sec=300),
               hand("11:45:00", "meditation", duration_sec=900),
               hand("11:40:00", "r02", gym_id="eg", reps=10, weight_lb=80, duration_sec=60)]
        posted, skipped = self.run_plan(jog(), log)
        self.assertEqual(len(posted), 1, skipped)

    def test_overrides_post_a_held_back_activity(self):
        log = [hand("11:40:00", "treadmill", duration_sec=1800)]
        posted, _ = self.run_plan(jog(), log, allow_dupes=True)
        self.assertEqual(len(posted), 1)
        posted, _ = self.run_plan(jog() + jog(aid="24000000021", start="11:50", end="11:55"), log, only_ids=["24000000020"])
        self.assertEqual([p[0] for p in posted], ["24000000020"])

    def test_override_flags_from_the_command_line(self):
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        day = (C.local_today() - P.timedelta(days=1)).isoformat()  # the script skips days older than zones.json's since_days
        with open(os.path.join(d, "cardio-minutes.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(jog()[0]))
            w.writeheader()
            w.writerows(jog(day=day, atype="running"))
        L.write_months(os.path.join(d, "log"), {}, [{"id": "e1", **hand("11:40:00", "treadmill", day=day, duration_sec=1800)}])
        def run(*extra):
            r = subprocess.run([sys.executable, os.path.join(HERE, "post_zone_records.py"), "--cardio", "cardio-minutes.csv", "--log-dir", "log",
                                "--equipment", "none", "--dry-run", *extra], cwd=d, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout
        self.assertIn("possible manual duplicate", run())
        for flags in (["--post-possible-duplicates"], ["--activity-ids", "24000000020"]):
            out = run(*flags)
            self.assertNotIn("possible manual duplicate", out)
            self.assertIn("+ 24000000020 running", out)

    def test_classify_entry_matches_lib_classify(self):
        m = P.machine_info_map(GYMS)
        cases = [({"machine_id": "meditation", "gym_id": "generic", "duration_sec": 60}, "other"),
                 ({"machine_id": "elbow-planks", "gym_id": "generic", "duration_sec": 60}, "strength"),
                 ({"machine_id": "treadmill", "gym_id": "generic", "duration_sec": 60}, "cardio"),
                 ({"machine_id": "walk", "gym_id": "generic"}, "other"),           # no log_type in the fixture: weight
                 ({"machine_id": "r02", "gym_id": "eg", "reps": 10}, "strength"),
                 ({"machine_id": "r02", "gym_id": "eg", "hr_avg_bpm": 120}, "cardio"),
                 ({"machine_id": "r02", "gym_id": "eg", "zone2_min": 1.5}, "cardio"),
                 ({"machine_id": "gone", "duration_sec": 600}, "cardio"),          # machine no longer exists
                 ({"machine_id": "gone"}, "other")]
        for e, want in cases:
            self.assertEqual(P.classify_entry(e, m), want, e)


def rd(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class MonthFiles(unittest.TestCase):
    """Format version 3: log/YYYY-MM.json, written byte for byte as lib/months.js writes it."""

    def test_split_order_and_text(self):
        m = L.split_log(MONTH_SAMPLE)
        self.assertEqual(sorted(m), ["2026-10.json", "2026-11.json"])
        self.assertEqual([e["id"] for e in m["2026-11.json"]], ["c", "d", "a"])   # newest first, a day keeps its order
        text = L.month_to_text(m["2026-10.json"])
        self.assertEqual(text, '[\n{"id":"b","date":"2026-10-31","set":1,"duration_sec":1800,"speed_mph":3.3}\n]\n')
        self.assertEqual(L.month_to_text([]), "[]\n")
        self.assertEqual([e["id"] for e in L.join_months(m)], ["c", "d", "a", "b"])
        self.assertEqual(L.month_name_of({"date": "bad"}), L.UNDATED)

    def test_identical_to_javascript(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        script = ("import('./lib/months.js').then(m => { const log = JSON.parse(process.argv[1]); const s = m.splitLog(log);"
                  " process.stdout.write(JSON.stringify(Object.fromEntries(Object.entries(s).map(([p, e]) => [p, m.monthToText(e)])))); })")
        js = subprocess.run(["node", "-e", script, "--", json.dumps(MONTH_SAMPLE)], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(js.returncode, 0, js.stderr)
        out = json.loads(js.stdout)
        py = {f"log/{k}": L.month_to_text(v) for k, v in L.split_log(MONTH_SAMPLE).items()}
        self.assertEqual(out, py)

    def test_write_months_touches_only_changed_months(self):
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        log_dir = os.path.join(d, "log")
        self.assertEqual(L.write_months(log_dir, {}, MONTH_SAMPLE), ["2026-10.json", "2026-11.json"])
        before = L.read_months(log_dir)
        self.assertEqual(L.write_months(log_dir, before, L.join_months(before)), [])
        new = [{"id": "n", "date": "2026-11-06", "set": 1}] + L.join_months(before)
        self.assertEqual(L.write_months(log_dir, before, new), ["2026-11.json"])
        left = [e for e in new if e["date"].startswith("2026-11")]
        self.assertEqual(L.write_months(log_dir, L.read_months(log_dir), left), ["2026-10.json"])
        self.assertFalse(os.path.exists(os.path.join(log_dir, "2026-10.json")))


class PostingLayouts(unittest.TestCase):
    """post_zone_records.py end to end, in each layout a repo can be in during the 0.3.0 upgrade."""

    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        rows = [{"date": "2026-11-07", "activity_id": "24000000123", "activity_type": "walking", "minute": f"2026-11-07 08:{m:02d}",
                 "hr_avg_bpm": "105.0", "covered_sec": "60"} for m in range(20)]
        with open(os.path.join(self.d, "cardio-minutes.csv"), "w", newline="") as f:
            f.write(",".join(CM.FIELDNAMES) + "\n" + "".join(",".join(r[k] for k in CM.FIELDNAMES) + "\n" for r in rows))
        write_json(os.path.join(self.d, "zones.json"), {"rhr_bpm": 60, "hr_max_bpm": 180})
        self.old = [{"id": "o1", "date": "2026-10-02", "gym_id": "generic", "machine_id": "push-ups", "set": 1, "variant": [], "reps": 5}]

    def run_post(self, *log_args):
        return subprocess.run([sys.executable, os.path.join(HERE, "post_zone_records.py"), "--cardio", "cardio-minutes.csv", *log_args,
                               "--zones", "zones.json", "--equipment", os.path.join(ROOT, "equipment"), "--mapping", "none.json"],
                              cwd=self.d, capture_output=True, text=True, timeout=60)

    def test_months_layout_writes_only_the_new_rows_month(self):
        L.write_months(os.path.join(self.d, "log"), {}, self.old)
        oct_before = rd(os.path.join(self.d, "log", "2026-10.json"))
        r = self.run_post("--log-dir", "log")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        months = L.read_months(os.path.join(self.d, "log"))
        self.assertEqual([e["garmin_id"] for e in months["2026-11.json"]], ["24000000123"])
        self.assertEqual(rd(os.path.join(self.d, "log", "2026-10.json")), oct_before)
        self.assertFalse(os.path.exists(os.path.join(self.d, "workout-log.json")))
        self.assertFalse(os.path.exists(os.path.join(self.d, "workout-log.csv")), "the CSV is rebuilt by build-csv.yml")
        again = self.run_post("--log-dir", "log")
        self.assertIn("nothing to post", again.stdout)

    def test_not_split_yet_old_workflow_keeps_working(self):
        with open(os.path.join(self.d, "workout-log.json"), "w") as f:
            f.write(L.to_json(self.old))
        r = self.run_post("--log-json", "workout-log.json", "--log-csv", "workout-log.csv")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        log = json.loads(rd(os.path.join(self.d, "workout-log.json")))
        self.assertEqual(len(log), 2)
        self.assertEqual(rd(os.path.join(self.d, "workout-log.csv")), L.to_csv(log))
        self.assertFalse(os.path.exists(os.path.join(self.d, "log")))

    def test_not_split_yet_new_workflow_writes_the_single_file(self):
        with open(os.path.join(self.d, "workout-log.json"), "w") as f:
            f.write(L.to_json(self.old))
        r = self.run_post("--log-dir", "log")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(len(json.loads(rd(os.path.join(self.d, "workout-log.json")))), 2)
        self.assertFalse(os.path.exists(os.path.join(self.d, "log")))

    def test_split_repo_with_the_old_workflow_is_refused_and_nothing_written(self):
        L.write_months(os.path.join(self.d, "log"), {}, self.old)
        before = rd(os.path.join(self.d, "log", "2026-10.json"))
        r = self.run_post("--log-json", "workout-log.json", "--log-csv", "workout-log.csv")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Replace .github/workflows/garmin.yml", r.stderr)
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "log"))), ["2026-10.json"])
        self.assertEqual(rd(os.path.join(self.d, "log", "2026-10.json")), before)
        self.assertFalse(os.path.exists(os.path.join(self.d, "workout-log.json")))

    def test_new_repo_with_the_new_workflow_starts_months(self):
        r = self.run_post("--log-dir", "log")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "log"))), ["2026-11.json"])


class CardioMinutes(unittest.TestCase):
    def test_minute_split_uses_tz(self):
        tz = ZoneInfo("America/New_York")
        t0 = datetime(2026, 11, 5, 7, 0, 30, tzinfo=tz).timestamp()  # 07:00:30 local
        samples = [(t0, 100.0), (t0 + 60, 120.0)]  # 100 bpm for 30 s (cap), 120 for 1 s
        rows = CM.activity_to_rows("1", "walking", samples, tz)
        by = {r["minute"]: r for r in rows}
        self.assertEqual(by["2026-11-05 07:00"]["covered_sec"], "30")
        self.assertEqual(by["2026-11-05 07:00"]["hr_avg_bpm"], "100.0")
        self.assertEqual(by["2026-11-05 07:01"]["covered_sec"], "1")
        self.assertEqual(set(rows[0]), set(CM.FIELDNAMES))
        rows_la = CM.activity_to_rows("1", "walking", samples, ZoneInfo("America/Los_Angeles"))
        self.assertIn("2026-11-05 04:00", {r["minute"] for r in rows_la})

    def test_extract_hr_samples(self):
        details = {"metricDescriptors": [{"key": "directTimestamp", "metricsIndex": 0}, {"key": "directHeartRate", "metricsIndex": 1}],
                   "activityDetailMetrics": [{"metrics": [2000, 90]}, {"metrics": [1000, 80]}, {"metrics": [3000, None]}, {"metrics": [4000, 0]}]}
        self.assertEqual(CM.extract_hr_samples(details), [(1.0, 80.0), (2.0, 90.0)])
        self.assertEqual(CM.extract_hr_samples({}), [])


if __name__ == "__main__":
    unittest.main()
