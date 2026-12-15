import { ref, computed, watch, onMounted, onBeforeUnmount } from "vue";
import { store, api, clone, fail } from "../core.js";

// The status bar: the strip between the clock and the date (display/modules/status.py, settings in
// common/status_bar.py). Widgets line up like a taskbar: "taskbar" ones from the left, "tray" ones from the right.

const BIN_STYLE = { GARBAGE: "rgb(70,45,25)", RECYCLE: "rgb(0,40,80)", GREEN: "rgb(0,70,35)" };
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

// The section with every key the display would default filled in, in both the saved and the draft copy, so opening
// the page isn't an unsaved change. Widget types the list doesn't name yet are added, switched off.
function fillDefaults(meta) {
  for (const root of [store.saved, store.draft]) {
    const mods = root.modules = root.modules || {};
    const sb = mods.status_bar = mods.status_bar || {};
    const d = meta.defaults;
    if (!Array.isArray(sb.widgets)) sb.widgets = clone(d.widgets);
    for (const [type, t] of Object.entries(meta.types)) {
      if (!sb.widgets.some((w) => w.type === type))
        sb.widgets.push({ type, place: (d.widgets.find((x) => x.type === type) || {}).place || "taskbar", on: false });
      const w = sb.widgets.find((x) => x.type === type);
      for (const [k, o] of Object.entries(t.options || {})) if (w[k] === undefined) w[k] = o.default;
    }
    if (!sb.idle) sb.idle = { text: typeof sb.default_message === "string" ? sb.default_message : d.idle.text };
    if (!sb.idle.look) sb.idle.look = "message";
    if (!sb.pickup_schedule) sb.pickup_schedule = clone(d.pickup_schedule);
  }
  return store.draft.modules.status_bar;
}

// The bottom strip of the wall's live mirror.
const StripView = {
  setup() {
    const src = ref("");
    const err = ref("");
    let timer, last, alive = true;
    const loop = async () => {
      if (!alive) return;
      try {
        const r = await fetch(`/api/display/frame.png?scale=2&t=${Date.now()}`);
        if (r.ok) {
          const url = URL.createObjectURL(await r.blob());
          src.value = url;
          if (last) URL.revokeObjectURL(last);
          last = url;
          err.value = "";
        } else err.value = r.status === 404 ? "The live view needs the v2 display." : "Display unreachable.";
      } catch { err.value = "Display unreachable."; }
      timer = setTimeout(loop, 400);
    };
    onMounted(loop);
    onBeforeUnmount(() => { alive = false; clearTimeout(timer); if (last) URL.revokeObjectURL(last); });
    return { src, err };
  },
  template: `<div class="led" style="padding:8px">
    <div v-if="src && !err" style="position:relative; overflow:hidden; aspect-ratio: 448 / 17">
      <img :src="src" alt="The status bar on the wall now" style="position:absolute; left:0; bottom:0; width:100%; height:auto; image-rendering:pixelated"></div>
    <div v-else class="placeholder" style="aspect-ratio: 448 / 17; padding: 4px">{{ err || 'Connecting to the display…' }}</div></div>`,
};

export const StatusBar = {
  components: { StripView },
  setup() {
    const meta = ref(null);
    // Save and Discard replace store.draft (and a save store.saved): fill the new copies in before they're drawn,
    // and always edit the current draft.
    watch(() => [store.saved, store.draft, meta.value], () => { if (meta.value) fillDefaults(meta.value); }, { flush: "sync" });
    const sb = computed(() => (meta.value ? store.draft.modules.status_bar : null));
    onMounted(async () => {
      try { meta.value = await api("/api/status_bar/meta"); } catch (e) { fail(e); }
    });

    const today = iso(new Date());
    const newDate = ref("");
    const upcoming = computed(() => Object.keys(sb.value?.pickup_schedule || {}).filter((d) => d >= today).sort());
    const past = computed(() => Object.keys(sb.value?.pickup_schedule || {}).filter((d) => d < today));
    const last = computed(() => upcoming.value[upcoming.value.length - 1]);
    const runsOutSoon = computed(() => !last.value || (new Date(last.value) - new Date(today)) / 86400000 < 30);
    const weekday = (d) => new Date(d + "T12:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });

    const toggleBin = (d, bin) => {
      const bins = sb.value.pickup_schedule[d];
      const i = bins.indexOf(bin);
      if (i >= 0) { if (bins.length > 1) bins.splice(i, 1); }
      else { bins.push(bin); bins.sort((a, b) => meta.value.bins.indexOf(a) - meta.value.bins.indexOf(b)); }
    };
    const canAdd = computed(() => !!newDate.value && newDate.value >= today && !sb.value?.pickup_schedule[newDate.value]);
    const addDate = () => {
      if (!canAdd.value) return;
      sb.value.pickup_schedule[newDate.value] = ["RECYCLE", "GREEN"];
      newDate.value = "";
    };
    // The Wednesday of the week after the last pickup (a holiday week's Thursday is moved by hand), garbage every
    // other week: the usual pattern, edit as needed.
    const addWeek = () => {
      const all = Object.keys(sb.value.pickup_schedule).sort();
      const lastD = all[all.length - 1];
      const next = new Date((lastD || today) + "T12:00");
      do next.setDate(next.getDate() + 1); while (next.getDay() !== 3 || (lastD && (next - new Date(lastD + "T12:00")) / 86400000 < 5));
      while (iso(next) < today) next.setDate(next.getDate() + 7);
      const prev = lastD ? sb.value.pickup_schedule[lastD] : ["GARBAGE"];
      sb.value.pickup_schedule[iso(next)] = prev.includes("GARBAGE") ? ["RECYCLE", "GREEN"] : ["GARBAGE", "RECYCLE", "GREEN"];
    };
    const removePast = () => { for (const d of past.value) delete sb.value.pickup_schedule[d]; };

    return { meta, sb, upcoming, past, last, runsOutSoon, weekday, toggleBin, newDate, canAdd, addDate, addWeek, removePast,
      BIN_STYLE, today, live: computed(() => store.display?.status) };
  },
  template: `<div class="page">
    <div class="page-head"><div class="grow"><h1>Status bar</h1><p>The strip between the clock and the date. Widgets sit side by side like a taskbar: taskbar widgets from the left, tray widgets from the right. Order is priority: when the bar is full, the ones lower down switch to a compact form first, then take turns in one slot, and any that still don't fit are left out. A widget with nothing to show takes no room.</p></div></div>

    <div class="card"><div class="card-head"><span class="live">LIVE</span><h3>On the wall now</h3></div>
      <div class="card-body stack"><StripView/>
        <div class="faint" style="font-size:12.5px">Try unsaved changes with "Preview on display" below; the strip shows them within a second.</div></div></div>

    <template v-if="sb">
    <div class="card"><div class="card-head"><Icon name="PanelBottom" :size="16"/><h3>Widgets</h3></div>
      <div class="list" v-sortable="{ list: sb.widgets, handle: '.handle' }">
        <div class="list-row" v-for="w in sb.widgets" :key="w.type">
          <span class="handle"><Icon name="GripVertical" :size="16"/></span>
          <Toggle :modelValue="w.on !== false" @update:modelValue="v => w.on = v"/>
          <div style="flex:1; min-width: 220px"><b>{{ meta.types[w.type]?.name || w.type }}</b>
            <div class="faint" style="font-size:12.5px">{{ meta.types[w.type]?.about }}</div></div>
          <select class="input" style="width: 170px" v-for="(o, k) in (meta.types[w.type]?.options || {})" :key="k"
                  v-model="w[k]" :title="o.label"><option v-for="c in o.choices" :key="c[0]" :value="c[0]">{{ c[1] }}</option></select>
          <span v-if="meta.types[w.type]?.fills" class="faint" style="font-size:12.5px; width: 140px; text-align:right">Fills the free room</span>
          <Seg v-else :modelValue="w.place || 'taskbar'" @update:modelValue="v => w.place = v"
               :options="[{value: 'taskbar', label: 'Taskbar'}, {value: 'tray', label: 'Tray'}]"/>
        </div>
      </div></div>

    <div class="card"><div class="card-head"><Icon name="MessageSquare" :size="16"/><h3>When nothing shows</h3></div>
      <div class="card-body stack">
        <Field label="Look" hint="What the bar shows when no widget has anything to show.">
          <Seg v-model="sb.idle.look" :options="[{value: 'message', label: 'Message'}, {value: 'stars', label: 'Stars and a cat'}, {value: 'blank', label: 'Nothing'}]"/></Field>
        <Field v-if="sb.idle.look === 'message'" label="Message" hint="Leave empty for none.">
          <input class="input" style="max-width: 320px" v-model="sb.idle.text" maxlength="80"></Field>
      </div></div>

    <div class="card"><div class="card-head"><Icon name="Trash2" :size="16"/><h3>Garbage day schedule</h3>
        <span class="pill" :class="runsOutSoon ? 'bad' : ''">{{ last ? 'until ' + last : 'empty' }}</span></div>
      <div class="card-body stack">
        <div class="callout" v-if="runsOutSoon"><Icon name="TriangleAlert" :size="15"/>The schedule runs out {{ last ? 'on ' + last : 'now' }}: add the next pickup days so the labels keep showing.</div>
        <div class="list">
          <div class="list-row" v-for="d in upcoming" :key="d">
            <span class="mono" style="width: 150px" :class="{faint: d !== today}">{{ weekday(d) }}</span>
            <button v-for="b in meta.bins" :key="b" class="btn sm" @click="toggleBin(d, b)"
                    :style="sb.pickup_schedule[d].includes(b) ? {background: BIN_STYLE[b], color: '#fff', borderColor: BIN_STYLE[b]} : {opacity: .45}">{{ b }}</button>
            <span class="spacer"></span>
            <button class="btn sm ghost icon-only" title="Remove this day" @click="delete sb.pickup_schedule[d]"><Icon name="X" :size="14"/></button>
          </div>
        </div>
        <div class="row">
          <button class="btn sm" @click="addWeek"><Icon name="Plus" :size="14"/>Add the next week</button>
          <input class="input" type="date" style="max-width: 170px" v-model="newDate">
          <button class="btn sm" :disabled="!canAdd" @click="addDate"><Icon name="CalendarPlus" :size="14"/>Add this day</button>
          <span class="spacer"></span>
          <button class="btn sm ghost" v-if="past.length" @click="removePast">Remove {{ past.length }} past days</button>
        </div>
        <div class="faint" style="font-size:12.5px">Click a bin to add it to that day or take it off. The labels show on the day, left to right in this order.</div>
      </div></div>
    </template>
    <div class="faint" v-else>Loading…</div>
  </div>`,
};
