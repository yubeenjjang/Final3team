import json
import unittest

from agents.conversation_memory import (
    TTL_SECONDS, ConversationMemory, ConversationMemoryStore, advance_memory,
    resolve_festival_id,
)


FESTIVAL_A = "fst_123456"
FESTIVAL_B = "fst_654321"
CONVERSATION = "cv_123456"


class _Redis:
    def __init__(self):
        self.values = {}
        self.ttl = None

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, *, ex):
        self.values[key] = value
        self.ttl = ex


class ConversationMemoryTests(unittest.TestCase):
    def test_keeps_only_explicit_conditions_in_same_festival(self):
        state = advance_memory(ConversationMemory(), festival_id=FESTIVAL_A,
                               explicit_context={"region": "SEOUL", "status": "ongoing"},
                               capability_flags={"crowd_supported": True})
        next_state = advance_memory(state, explicit_context={"date_from": "2026-12-08"})
        self.assertEqual(next_state.festival_id, FESTIVAL_A)
        self.assertEqual(next_state.context, {
            "region": "SEOUL", "status": "ongoing", "date_from": "2026-12-08",
        })
        self.assertEqual(next_state.capability_flags, {"crowd_supported": True})

    def test_changing_festival_clears_previous_conditions_and_flags(self):
        previous = ConversationMemory(FESTIVAL_A, {"status": "ongoing"},
                                      {"crowd_supported": True})
        changed = advance_memory(previous, festival_id=FESTIVAL_B)
        self.assertEqual(changed, ConversationMemory(FESTIVAL_B))

    def test_rejects_raw_message_and_route_body(self):
        for key in ("message", "route_candidates", "destination", "access_token"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                advance_memory(ConversationMemory(), explicit_context={key: "private"})

    def test_redis_round_trip_has_short_allowlisted_payload_and_ttl(self):
        redis = _Redis()
        store = ConversationMemoryStore(redis)
        self.assertEqual(store.load(CONVERSATION), ConversationMemory())
        state = advance_memory(ConversationMemory(), festival_id=FESTIVAL_A,
                               explicit_context={"status": "ongoing"})
        store.save(CONVERSATION, state)
        self.assertEqual(store.load(CONVERSATION), state)
        self.assertEqual(redis.ttl, TTL_SECONDS)
        self.assertEqual(set(json.loads(next(iter(redis.values.values())))),
                         {"festival_id", "context", "capability_flags"})

    def test_rejects_invalid_conversation_id_and_unexpected_stored_fields(self):
        redis = _Redis()
        store = ConversationMemoryStore(redis)
        with self.assertRaises(ValueError):
            store.load("cv_../../secret")
        redis.values["assistant:memory:" + CONVERSATION] = json.dumps({
            "festival_id": FESTIVAL_A, "context": {}, "capability_flags": {},
            "route_body": "private",
        })
        with self.assertRaises(ValueError):
            store.load(CONVERSATION)

    def test_authorized_run_can_carry_selection_then_clear_on_change(self):
        store = ConversationMemoryStore(_Redis())
        self.assertEqual(resolve_festival_id(store, CONVERSATION, FESTIVAL_A,
                                             save_selection=True), FESTIVAL_A)
        self.assertEqual(resolve_festival_id(store, CONVERSATION, None,
                                             save_selection=False), FESTIVAL_A)
        store.save(CONVERSATION, advance_memory(store.load(CONVERSATION),
                                                explicit_context={"status": "ongoing"}))
        self.assertEqual(resolve_festival_id(store, CONVERSATION, FESTIVAL_B,
                                             save_selection=True), FESTIVAL_B)
        self.assertEqual(store.load(CONVERSATION), ConversationMemory(FESTIVAL_B))

    def test_retry_does_not_save_old_selection_over_newer_one(self):
        store = ConversationMemoryStore(_Redis())
        resolve_festival_id(store, CONVERSATION, FESTIVAL_B, save_selection=True)
        self.assertEqual(resolve_festival_id(store, CONVERSATION, FESTIVAL_A,
                                             save_selection=False), FESTIVAL_A)
        self.assertEqual(store.load(CONVERSATION).festival_id, FESTIVAL_B)


if __name__ == "__main__":
    unittest.main()
