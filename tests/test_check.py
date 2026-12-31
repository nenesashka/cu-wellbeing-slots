import datetime as dt
import json
import os
import unittest
from unittest import mock
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check


def page(event_id, registration_open, entries):
    data = {"id": event_id, "reg_open": registration_open, "recurring_events": entries}
    return "<script>(function(){return " + json.dumps(data) + ";})()</script>"


class CheckTests(unittest.TestCase):
    def test_widget_model_supplies_recurring_slots_without_loading_event_page(self):
        body = "careSlotCallback(" + json.dumps({
            "id": 3558805, "name": "Психолог Лилия Павлова (онлайн)", "reg_open": False,
            "recurring_events": [{"id": 42, "date_iso8601": "2030-11-17T16:30:00+03:00",
                                  "tickets_limited": False, "tickets_left": None,
                                  "unavaliable": False}]
        }) + ");"
        with mock.patch.object(check, "fetch_url", return_value=body) as fetch:
            result = check.check_event("lilia", 3558805)
        self.assertEqual([slot["id"] for slot in result["slots"]], ["42"])
        self.assertTrue(result["registration_open"])
        self.assertEqual(result["mode"], "онлайн")
        self.assertIn("/api/event_model?", fetch.call_args.args[0])
        with self.assertRaises(ValueError):
            check.parse_event_model(body, 3219855)

    def test_location_follows_timepad_event_title(self):
        self.assertEqual(check.appointment_mode(
            "Психолог Светлана Шутькова (оффлайн, Центральный телеграф, медблок)"),
            "очно · Центральный телеграф, медблок")
        self.assertEqual(check.appointment_mode(
            "Психолог Светлана Шутькова (оффлайн, другой корпус)"),
            "очно · другой корпус")
        self.assertEqual(check.appointment_mode("Психолог Лилия Павлова (онлайн)"), "онлайн")
        self.assertEqual(check.appointment_mode("Психолог без места"), "")

    def test_two_events_are_kept_distinct_and_slots_are_filtered(self):
        now = dt.datetime(2026, 10, 25, tzinfo=dt.timezone.utc)
        entries = [
            {"id": 20, "date_iso8601": "2026-11-02T14:00:00+03:00", "tickets_left": 1, "unavaliable": False},
            {"id": 21, "date_iso8601": "2026-11-01T11:15:00+03:00", "tickets_left": 2, "unavaliable": False},
            {"id": 22, "date_iso8601": "2026-10-24T11:15:00+03:00", "tickets_left": 1, "unavaliable": False},
            {"id": 23, "date_iso8601": "2026-11-03T11:15:00+03:00", "tickets_left": 0, "unavaliable": False},
            {"id": 24, "date_iso8601": "2026-11-04T11:15:00+03:00", "tickets_left": 1, "unavaliable": True},
            {"id": 25, "date_iso8601": "2026-11-05T16:30:00+03:00", "tickets_left": None,
             "tickets_limited": False, "unavaliable": False},
        ]
        result = check.parse_event(page(3558805, True, entries), 3558805, now)
        self.assertEqual([slot["id"] for slot in result["slots"]], ["21", "20", "25"])
        self.assertEqual(result["slots"][0]["start"], "2026-11-01T11:15:00+03:00")
        with self.assertRaises(ValueError):
            check.parse_event(page(3558805, True, entries), 3219855, now)
        recurring = check.parse_event(page(3219855, False, entries), 3219855, now)
        self.assertTrue(recurring["registration_open"],
                        "available child slots override the parent's closed flag")
        self.assertEqual([slot["id"] for slot in recurring["slots"]], ["21", "20", "25"])
        closed = check.parse_event(page(3219855, False, []), 3219855, now)
        self.assertFalse(closed["registration_open"])
        self.assertEqual(closed["slots"], [])

    def test_partial_source_failure_delivers_both_statuses_once(self):
        delivered = []
        def fake_check(name, _event_id):
            if name == "lilia":
                raise TimeoutError("source unavailable")
            return {"registration_open": True, "slots": [{"id": "1", "start": "2026-11-01T11:15:00+03:00"}]}
        with mock.patch.object(check, "check_event", side_effect=fake_check), \
             mock.patch.object(check, "deliver", side_effect=delivered.append), \
             mock.patch.dict(os.environ, {"CHECK_SOURCE": "workflow_dispatch"}):
            with self.assertRaisesRegex(RuntimeError, "One or more"):
                check.main()
        self.assertEqual(len(delivered), 1)
        self.assertEqual(set(delivered[0]["events"]), {"svetlana", "lilia"})
        self.assertEqual(delivered[0]["events"]["lilia"], {"error": "source_unavailable"})
        self.assertEqual(delivered[0]["source"], "workflow_dispatch")
        self.assertLessEqual(dt.datetime.fromisoformat(delivered[0]["started_at"]),
                             dt.datetime.fromisoformat(delivered[0]["checked_at"]))

    def test_scheduled_dispatch_carries_timer_timestamp(self):
        delivered = []
        result = {"registration_open": False, "slots": [], "mode": "онлайн"}
        with mock.patch.object(check, "check_event", return_value=result), \
             mock.patch.object(check, "deliver", side_effect=delivered.append), \
             mock.patch.dict(os.environ, {"CHECK_SOURCE": "schedule",
                                       "SCHEDULED_AT": "2027-01-02T06:22:00Z"}):
            check.main()
        self.assertEqual(delivered[0]["source"], "schedule")
        self.assertEqual(delivered[0]["scheduled_at"], "2027-01-02T06:22:00Z")


if __name__ == "__main__":
    unittest.main()
