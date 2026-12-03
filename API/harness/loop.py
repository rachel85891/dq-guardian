"""loop.py: run while stop_reason == 'tool_use'; all tool_results go back in one message."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from obs import clock, tracing
from shared.domain import Domain

from . import caching, compaction, context, say, tools
from .history import History
from .tokens import Meter, call_cost

MAX_STEPS = 12
MAX_TOKENS = 4096


class StepLimitExceeded(RuntimeError):
    """The model kept calling tools for MAX_STEPS rounds in a single turn."""


@dataclass
class TurnResult:
    text: str
    tools_used: list[str] = field(default_factory=list)
    stop_reason: str = "end_turn"
    trace_id: str = ""
    spans: list[dict[str, Any]] = field(default_factory=list)


def run_turn(client: Any, model: str, history: History, domain: Domain, meter: Meter, user_text: str,
             effort: str = "medium", *, user_id: str = "anonymous", session_id: str = "local",
             system: list[dict[str, Any]] | None = None, agent_version: str = "1.0") -> TurnResult:
    meter.start()
    system = system or context.SYSTEM
    # step 2a: one `agent` observation per turn; user_id / session_id propagate to every child observation
    with tracing.propagate(user_id=user_id, session_id=session_id),             tracing.observe("agent", "turn", input=user_text, metadata={"agent_version": agent_version}) as turn:
        try:
            compaction.maybe_compact(client, model, history, meter, tools.SCHEMAS, system)
            history.append({"role": "user", "content": context.build_user_content(domain, user_text)})
            result = _converse(client, model, history, domain, meter, effort, system)
            turn.update(output=result.text)
            result.trace_id = turn.trace_id
            return result
        except Exception as exc:
            # Keep roles alternating so a later turn can still be sent (every tool_use is answered before any raise).
            messages = history.messages()
            if messages and messages[-1]["role"] == "user":
                history.append({"role": "assistant", "content": [{"type": "text", "text": f"[turn aborted: {exc!r}]"}]})
            raise
        finally:
            meter.finish()


def _converse(client: Any, model: str, history: History, domain: Domain, meter: Meter, effort: str,
              system: list[dict[str, Any]]) -> TurnResult:
    used: list[str] = []
    for _ in range(MAX_STEPS):
        schemas, cached_system, messages = caching.apply(tools.SCHEMAS, system, history.messages())
        say("loop.py", f"model call #{meter.cur['calls'] + 1}")
        # step 2b: one `generation` observation per model call, with model, token usage and cost
        with tracing.observe("generation", "model_call", model=model, input={"messages": len(messages)}) as gen:
            response = client.messages.create(model=model, max_tokens=MAX_TOKENS, tools=schemas, system=cached_system,
                                              messages=messages, output_config={"effort": effort})
            gen.update(output=[b.model_dump(exclude_none=True) for b in response.content],
                       usage_details={"input": response.usage.input_tokens or 0, "output": response.usage.output_tokens or 0},
                       cost_details=call_cost(response.usage))
        meter.add(response.usage)
        content = [b.model_dump(exclude_none=True) for b in response.content]  # thinking blocks kept verbatim
        history.append({"role": "assistant", "content": content})
        calls = [b for b in content if b["type"] == "tool_use"]
        if response.stop_reason == "tool_use":
            used += [b["name"] for b in calls]
            history.append({"role": "user", "content": tools.run_tool_uses(domain, content, _mock_delay(client))})
            continue
        if calls:  # cut off (max_tokens/refusal) mid tool call: answer it so the history stays valid
            note = f"not executed: response ended with stop_reason={response.stop_reason}"
            history.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": b["id"], "content": note, "is_error": True} for b in calls]})
        say("loop.py", f"stop_reason={response.stop_reason}")
        text = "".join(b["text"] for b in content if b["type"] == "text")
        return TurnResult(text, used, response.stop_reason)
    raise StepLimitExceeded(f"no final answer after {MAX_STEPS} model calls")


def _mock_delay(client: Any) -> Any:
    """Only the mock backend simulates tool time; with the real API the tools take what they take."""
    simulate = getattr(client, "tool_delay", None)
    return (lambda name: clock.sleep(simulate(name))) if simulate else None
