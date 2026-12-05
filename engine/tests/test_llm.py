import unittest
from types import SimpleNamespace as NS

from video_analysis.errors import LLMError
from video_analysis.llm import MAX_OUTPUT_TOKENS, GeminiLLM


def reply(text, finish="STOP"):
    usage = NS(prompt_token_count=1000, thoughts_token_count=500, candidates_token_count=100, prompt_tokens_details=[])
    return NS(text=text, usage_metadata=usage, candidates=[NS(finish_reason=NS(name=finish))])


class ScriptedModels:
    """Stands in for client.models: hands out scripted replies and keeps each request's config."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.configs = []

    def generate_content(self, model, contents, config):
        self.configs.append(config)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def llm_with(*replies):
    llm = GeminiLLM("test-key")
    llm.client = NS(models=ScriptedModels(*replies))
    return llm


def thinking(config):
    tc = config.thinking_config
    return None if tc is None else str(getattr(tc.thinking_level, "value", tc.thinking_level)).upper()


class GenerateTest(unittest.TestCase):
    def test_truncated_reply_gets_more_room(self):
        llm = llm_with(reply('{"a": [1, 2', "MAX_TOKENS"), reply('{"a": [1, 2]}'))
        data, record = llm.generate("m", ["hi"], schema=None, label="t", stage="watch", max_output_tokens=8192)
        self.assertEqual(data, {"a": [1, 2]})
        self.assertEqual([c.max_output_tokens for c in llm.client.models.configs], [8192, 16384])
        self.assertEqual(len(llm.calls), 2)
        self.assertEqual(record["cost_usd"], None)        # model "m" has no price on file

    def test_at_the_ceiling_it_thinks_less_once(self):
        llm = llm_with(reply('{"a": ', "MAX_TOKENS"), reply('{"a": 1}'))
        data, _ = llm.generate("m", ["hi"], schema=None, label="t", stage="merge",
                               max_output_tokens=MAX_OUTPUT_TOKENS)
        self.assertEqual(data, {"a": 1})
        first, second = llm.client.models.configs
        self.assertIsNone(thinking(first))
        self.assertEqual(thinking(second), "LOW")

    def test_gives_up_when_it_cannot_fit(self):
        llm = llm_with(reply('{"a": ', "MAX_TOKENS"), reply('{"a": 1}'))
        with self.assertRaises(LLMError):
            llm.generate("m", ["hi"], schema=None, label="t", stage="merge",
                         max_output_tokens=MAX_OUTPUT_TOKENS, thinking_level="low")
        self.assertEqual(len(llm.client.models.configs), 1)   # no paid retries that cannot help

    def test_bad_request_is_not_retried(self):
        bad = RuntimeError("400 INVALID_ARGUMENT")
        bad.code = 400
        llm = llm_with(bad, reply('{"a": 1}'))
        with self.assertRaises(LLMError):
            llm.generate("m", ["hi"], schema=None, label="t", stage="watch")
        self.assertEqual(len(llm.client.models.configs), 1)


if __name__ == "__main__":
    unittest.main()
