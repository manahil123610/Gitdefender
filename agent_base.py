"""Wraps every agent so it records a trace event (agent, tool, duration, summary)."""
import time


def traced(agent: str, tool: str, fatal: bool = False):
    def deco(fn):
        def run(state):
            started = time.time()
            try:
                update, summary, *rest = fn(state)
                status = rest[0] if rest else "ok"
                label_tool = rest[1] if len(rest) > 1 else tool
            except Exception as e:  # an agent failing must not crash the graph
                if fatal:
                    raise
                update, summary, status, label_tool = {}, f"failed: {str(e)[:160]}", "error", tool
            update = dict(update)
            update["trace"] = [{
                "agent": agent, "tool": label_tool,
                "duration_ms": int((time.time() - started) * 1000),
                "summary": summary, "status": status,
                "recheck": label_tool == "re-check",
            }]
            return update
        run.__name__ = fn.__name__
        return run
    return deco
