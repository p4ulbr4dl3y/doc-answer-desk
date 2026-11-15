"""Both answerers answer over the same fragments, so they must send the same instructions.

`plain` and `rewrite` used to carry a copy of the answer prompt each. A copy is a prompt that
drifts: an edit to one plugin leaves the other answering by older rules, and nothing fails. The
prompt now lives in `ocrrag_lib_answer.prompts`; this test keeps the two served strings equal,
because the settings types stay per-plugin and each one decides when to append the JSON block.
"""

from ocrrag_lib_answer import JSON_INSTRUCTION
from ocrrag_plugin_answerer_plain import PlainSettings
from ocrrag_plugin_answerer_plain import served_system_prompt as plain_prompt
from ocrrag_plugin_answerer_rewrite import (
    RewriteSettings,
)
from ocrrag_plugin_answerer_rewrite import (
    served_system_prompt as rewrite_prompt,
)


def test_the_served_answer_prompt_is_the_same_in_both_plugins():
    for json_verdict in (False, True):
        plain = plain_prompt(PlainSettings(json_verdict=json_verdict))
        rewrite = rewrite_prompt(RewriteSettings(json_verdict=json_verdict))
        assert plain == rewrite, f"answer prompts drifted apart at json_verdict={json_verdict}"


def test_the_json_block_is_appended_exactly_once():
    for prompt in (
        plain_prompt(PlainSettings(json_verdict=True)),
        rewrite_prompt(RewriteSettings(json_verdict=True)),
    ):
        assert prompt.count(JSON_INSTRUCTION) == 1
    for prompt in (
        plain_prompt(PlainSettings(json_verdict=False)),
        rewrite_prompt(RewriteSettings(json_verdict=False)),
    ):
        assert JSON_INSTRUCTION not in prompt


def test_a_configured_prompt_wins_over_the_shipped_one():
    assert plain_prompt(PlainSettings(system_prompt="свой")) == "свой"
    assert rewrite_prompt(RewriteSettings(system_prompt="свой")) == "свой"
