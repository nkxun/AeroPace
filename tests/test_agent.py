import json
import os
import unittest
from datetime import datetime
from unittest.mock import patch

import app
import commute_agent as agent
from data_clients import IST


NOW = datetime(2026, 1, 1, 12, 30, tzinfo=IST)


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AEROPACE_OLLAMA="0", OPENAQ_API_KEY=""))
        self.provider = self.enterContext(patch("data_clients._sync_get_json", side_effect=TimeoutError))

    async def test_hackathon_examples(self):
        r = await agent.interpret("Walk from Gomti Nagar to Charbagh tomorrow morning", NOW)
        self.assertEqual((r["parsed_origin"], r["parsed_destination"]), ("gomti_nagar", "charbagh"))
        self.assertEqual(r["parsed_mode"], "walk")
        self.assertTrue(r["needs_clarification"])
        for query in (
            "To FOET from Hazratganj",
            "Hazratganj se FOET cycle se jaana hai",
            "हजरतगंज से एफओईटी तक साइकिल",
        ):
            r = await agent.interpret(query, NOW)
            self.assertEqual((r["parsed_origin"], r["parsed_destination"]), ("hazratganj", "foet_lu"))
            self.assertFalse(r["needs_clarification"])

    async def test_no_guesses_or_network_for_ambiguous_queries(self):
        for query in (
            "Lucknow FOET to Charbagh later",
            "Hazratganj se FOET sham ko",
            "FOET to airport",
            "walk or cycle",
            "FOET to FOET",
            "what is a carpet?",
            "FOET to Charbagh at 25:00",
            "FOET to Charbagh in 14 hours",
        ):
            with self.subTest(query=query):
                r = await app.chat_parser(query, execute="1")
                self.assertTrue(r["needs_clarification"])
                self.assertNotIn("plan", r)
        self.provider.assert_not_called()

    async def test_times(self):
        for query, field, expected in (
            ("in 2 hours", "parsed_offset", 2),
            ("in 30 minutes", "depart_at", "2026-01-01T13:00"),
            ("Need to reach by 5pm", "arrive_by", "2026-01-01T17:00"),
            ("shaam 6 baje", "depart_at", "2026-01-01T18:00"),
            ("abhi", "parsed_offset", 0),
        ):
            self.assertEqual((await agent.interpret(query, NOW))[field], expected)
        late = NOW.replace(hour=23)
        self.assertEqual((await agent.interpret("kal subah 7 baje", late))["depart_at"], "2026-01-02T07:00")
        self.assertTrue((await agent.interpret("tomorrow 9 AM", NOW))["needs_clarification"])

    async def test_keep_pin_coordinates_and_existing_deadline(self):
        result = await app.chat_parser(
            "why this route?", "1", "walk", "26.9", "80.9", "26.88", "80.91", "2", "", "2099-01-01T01:00"
        )
        self.assertEqual(result["skill"], "explain-tradeoff")
        self.assertEqual(result["plan"]["origin"]["lat"], 26.9)
        self.assertEqual(result["plan"]["departure_offset_hr"], 2)
        self.assertTrue(result["plan"]["arrive_by"].startswith("2099"))
        self.assertIn("DEMO", result["explanation"])

    async def test_execute_named_route_and_stations(self):
        r = await app.chat_parser("गोमती नगर से चारबाग पैदल", "1")
        self.assertEqual(r["plan"]["evaluation"]["selected_mode"], "walk")
        self.assertIn("अनुमान", r["explanation"])
        s = await app.chat_parser("Show air quality stations", "1")
        self.assertFalse(s["station_data"]["is_live"])
        self.assertNotIn("plan", s)

    async def test_model_can_choose_a_skill_but_cannot_inject_trip_fields(self):
        os.environ["AEROPACE_OLLAMA"] = "1"
        conn = self.enterContext(patch("commute_agent.HTTPConnection")).return_value
        response = conn.getresponse.return_value
        response.status = 200
        for choice in (
            {"skill": "read-station-data"},
            {"skill": "bad"},
            {"skill": "plan-commute", "parsed_origin": "foet_lu"},
        ):
            response.read.return_value = json.dumps({"message": {"content": json.dumps(choice)}})
            result = await agent.interpret("How is the smog?", NOW)
            self.assertEqual(result["needs_clarification"], len(choice) > 1 or choice["skill"] == "bad")
            self.assertIsNone(result["parsed_origin"])
        conn.request.side_effect = TimeoutError()
        r = await agent.interpret("Charbagh to FOET by car", NOW)
        self.assertEqual(r["parser"], "rules")
        self.assertEqual(r["parsed_mode"], "car")
