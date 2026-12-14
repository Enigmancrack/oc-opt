/**
 * oc-opt context hint: one short line per model call with the current
 * optimization tier (peak/off-peak), budget and the AI lever interface.
 * Source: ~/.local/state/oc-opt/state.json (written by oc-opt daemon / watch).
 * Off: OC_OPT=off or ~/.config/opencode/oc-opt.off.
 */

import { existsSync, readFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"

const STATE = join(homedir(), ".local/state/oc-opt/state.json")
const CONFIG = join(homedir(), ".config/oc-opt/config.toml")
const OFF = join(homedir(), ".config/opencode/oc-opt.off")

interface SystemPart { type: string; text: string }
interface ContextEvent { system: SystemPart[] }
interface PluginContext { session: { hook(name: "context", callback: (event: ContextEvent) => void): Promise<unknown> } }

function targetContext(): number {
  try {
    const m = readFileSync(CONFIG, "utf8").match(/context_tokens\s*=\s*(\d+)/)
    return m ? Number(m[1]) : 50000
  } catch { return 50000 }
}

export default {
  id: "oc-opt",
  async setup(ctx: PluginContext): Promise<void> {
    await ctx.session.hook("context", (event) => {
      if (process.env.OC_OPT === "off" || existsSync(OFF)) return
      let state: Record<string, unknown>
      try { state = JSON.parse(readFileSync(STATE, "utf8")) } catch { return }
      const ts = Number(state.ts ?? 0)
      if (Date.now() / 1000 - ts > 7200) return
      const peak = Boolean(state.peak)
      const secs = Number(state.next_change_seconds ?? 0)
      const mins = Math.round(secs / 60)
      const tier = peak ? `PEAK (2x price) — next off-peak in ${mins}m` : `off-peak — next peak in ${mins}m`
      const hint = `[oc-opt] tier: ${tier} · ctx budget ${targetContext()} tok · levers: oc-opt catalog --json / oc-opt advise --json`
      event.system.push({ type: "text", text: hint })
    })
  },
}
