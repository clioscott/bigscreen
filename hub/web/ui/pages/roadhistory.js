// DriveBC page → History tab: every road event the job has seen in the screen's area, ongoing and ended.
import { ref, computed, watch, onMounted, onBeforeUnmount } from "vue";
import { api, dur } from "../core.js";

const span = (sec) => (sec >= 2 * 86400 ? `${Math.round(sec / 86400)} days` : dur(Math.max(0, sec)));

const GROUPS = {
  closure: { label: "Closures", colour: "#ff3228" },
  incident: { label: "Incidents", colour: "#ff8c00" },
  condition: { label: "Road conditions", colour: "#5aaaff" },
  construction: { label: "Construction", colour: "#ffc800" },
  planned: { label: "Planned", colour: "#aaaab4" },
  other: { label: "Other", colour: "#aaaab4" },
};
const RANGES = [{ value: 1, label: "24 h" }, { value: 7, label: "7 days" }, { value: 30, label: "30 days" }, { value: 0, label: "All" }];
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "");
const CHANGE = { description: "Description", severity: "Severity", closed: "Closed" };

export const RoadHistory = {
  setup() {
    const log = ref({ events: [], since: null });
    const loaded = ref(false);
    const days = ref(7);
    const q = ref("");
    const wallOnly = ref(false);
    const groups = ref(new Set(["closure", "incident", "condition", "other"]));    // construction & planned are long lists
    const open = ref(null);
    const load = async () => { try { log.value = await api(`/api/bc/roads/history?days=${days.value}`); loaded.value = true; } catch (e) { /* hub restarting */ } };
    watch(days, load);
    let poll;
    onMounted(() => { load(); poll = setInterval(load, 60000); });
    onBeforeUnmount(() => clearInterval(poll));

    const now = () => Date.now() / 1000;
    const inRange = computed(() => log.value.events.filter((e) => !days.value || e.active || now() - (e.last_seen || 0) < days.value * 86400));
    const counts = computed(() => {
      const c = {};
      for (const e of inRange.value) if (!wallOnly.value || e.shown) c[e.group] = (c[e.group] || 0) + 1;
      return c;
    });
    const rows = computed(() => {
      const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
      return inRange.value.filter((e) => groups.value.has(e.group) && (!wallOnly.value || e.shown)
        && words.every((w) => `${e.road} ${e.direction} ${e.description} ${e.landmark} ${e.where} ${e.kind}`.toLowerCase().includes(w)));
    });
    const shownRows = computed(() => rows.value.slice(0, 300));
    const toggle = (g) => { const s = new Set(groups.value); s.has(g) ? s.delete(g) : s.add(g); groups.value = s; };
    const started = (e) => e.created || e.start || e.first_seen;
    const lasted = (e) => span((e.active ? now() : e.ended || e.last_seen) - started(e));
    const chip = (e) => ({ text: e.closed ? "CLOSED" : e.kind, colour: GROUPS[e.group]?.colour || "#aaaab4" });
    return { GROUPS, RANGES, CHANGE, log, loaded, days, q, wallOnly, groups, open, counts, rows, shownRows, toggle, started, lasted, chip, when };
  },
  template: `<div class="stack">
    <div class="card"><div class="card-head"><Icon name="History" :size="15"/><h3>DriveBC history</h3>
        <span class="pill">{{ rows.length }}</span><span class="grow"></span>
        <Seg v-model="days" :options="RANGES"/></div>
      <div class="card-body stack">
        <div class="row" style="flex-wrap:wrap; gap:8px">
          <input class="input" v-model="q" placeholder="Search road, place or description" style="max-width:320px">
          <div class="chips">
            <span v-for="(g, id) in GROUPS" :key="id" class="chip" :class="{off: !groups.has(id)}" style="cursor:pointer; padding-right:11px" @click="toggle(id)">
              <span class="dot" :style="{background: g.colour}"></span>{{ g.label }} <span class="faint">{{ counts[id] || 0 }}</span></span></div>
          <ToggleRow v-model="wallOnly" label="Only what made the wall" style="flex:none"/>
        </div>
        <div class="faint" style="font-size:12.5px">Every event DriveBC listed in the screen's area, whatever the screen's settings, from
          {{ log.since ? when(log.since) : 'the next fetch' }} (while the DriveBC screen is on). Ongoing events first, then the most recently cleared.
          Kept for a year.</div>
      </div>
      <div class="list" v-if="shownRows.length">
        <template v-for="e in shownRows" :key="e.id">
          <div class="list-row" style="cursor:pointer; align-items:flex-start" @click="open = open === e.id ? null : e.id">
            <span class="pill" :style="{background: chip(e).colour, color: '#000', borderColor: chip(e).colour, flex: 'none'}">{{ chip(e).text }}</span>
            <span style="flex:1; min-width:0">
              <b>{{ e.road }}</b> <span class="faint">{{ e.direction }}</span>
              <span v-if="e.shown" class="pill accent" style="margin-left:6px" title="Was on the wall">wall</span>
              <span v-if="e.took_over" class="pill bad" style="margin-left:4px" title="Took the wall over">takeover</span>
              <div style="font-size:12.5px" :class="{ellipsis: open !== e.id}">{{ e.description }}</div></span>
            <span style="flex:none; text-align:right; font-size:12px">
              <span v-if="e.active" class="pill ok">ongoing</span><span v-else class="faint">cleared {{ when(e.ended || e.last_seen) }}</span>
              <div class="faint">{{ when(started(e)) }} · {{ lasted(e) }}</div></span>
          </div>
          <div v-if="open === e.id" class="card-body stack" style="font-size:12.5px; border-top:1px solid var(--line); background:var(--bg-2)">
            <div v-if="e.from || e.to"><span class="faint">Between</span> {{ e.from }}<span v-if="e.to"> and {{ e.to }}</span></div>
            <div v-if="e.landmark"><span class="faint">Near</span> {{ e.landmark }}</div>
            <div v-if="e.where" style="white-space:pre-line">{{ e.where }}</div>
            <div class="faint">{{ e.type }}{{ e.subtype ? ' · ' + e.subtype : '' }} · severity {{ (e.severity || '?').toLowerCase() }} · DriveBC id {{ e.id }}
              · first seen {{ when(e.first_seen) }} · last seen {{ when(e.last_seen) }}</div>
            <div v-if="(e.changes || []).length">
              <div class="faint">Changes</div>
              <div v-for="(c, i) in e.changes" :key="i" style="margin-top:4px"><span class="mono faint">{{ when(c.at) }}</span>
                <span v-for="(v, k) in c" :key="k"><template v-if="k !== 'at'"> · <b>{{ CHANGE[k] || k }}</b>: {{ k === 'closed' ? (v ? 'yes' : 'no') : v }}</template></span></div>
            </div>
          </div>
        </template>
        <div class="list-row faint" v-if="rows.length > shownRows.length" style="font-size:12.5px">Showing the first {{ shownRows.length }} of {{ rows.length }} — narrow the search to see the rest.</div>
      </div>
      <div class="card-body faint" v-else>{{ loaded ? (log.events.length ? 'Nothing matches these filters.' : 'No history yet — it starts with the next DriveBC fetch.') : 'Loading…' }}</div>
    </div>
  </div>`,
};
