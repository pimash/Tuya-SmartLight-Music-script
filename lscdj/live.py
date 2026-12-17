"""Shared by the live show of `run` and of the app: changes from the dashboard while the show runs."""
from .settings import save_settings


def apply_commands(cmds, engine, bulbs, state, now, persist):
    """Apply dashboard/app changes. state = {"dp": control mode, "extra": snapshot extras}; saves when persist."""
    for cmd in cmds:
        cmd = dict(cmd)
        new_dp = cmd.pop("dp", None)
        save = {}
        if new_dp and new_dp != state["dp"]:
            state["dp"] = new_dp
            state["extra"]["dp"] = new_dp
            for b in bulbs:
                b.set_mode(new_dp)
            save["dp"] = new_dp
            engine.note(engine.ev["t"] if engine.ev else 0.0, "setting", f"setting: dp = {new_dp}")
        if cmd:
            save.update(engine.apply(cmd, now))
        if save and persist:
            save_settings(save)
