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
      if (t.rules) fillRules(w, meta.rules_defaults);
      if (t.kinds) fillKinds(w, meta.kinds_defaults);
    }
    if (!sb.idle) sb.idle = { text: typeof sb.default_message === "string" ? sb.default_message : d.idle.text };
    if (!sb.idle.look) sb.idle.look = "message";
    if (!sb.pickup_schedule) sb.pickup_schedule = clone(d.pickup_schedule);
    if (!sb.style || typeof sb.style !== "object") sb.style = {};
    for (const [k, v] of Object.entries(meta.style_defaults)) if (sb.style[k] === undefined) sb.style[k] = v;
  }
  return store.draft.modules.status_bar;
}

// Next meeting's rules with every default filled in (common/meetings.py). The old "Calls only" setting becomes
// rules that leave meetings out.
function fillRules(w, d) {
  if (!w.rules) {
    w.rules = clone(d);
    if (w.show === "calls") w.rules.include = w.rules.include.filter((i) => i !== "meetings");
  }
  delete w.show;
  for (const [k, v] of Object.entries(d)) if (w.rules[k] === undefined) w.rules[k] = clone(v);
  for (const [k, v] of Object.entries(d.alert)) if (w.rules.alert[k] === undefined) w.rules.alert[k] = v;
}

// A list of words or prefixes: chips with an X, and a box that adds on Enter.
const TagList = {
  props: { list: Array, placeholder: String },
  setup(props) {
    const entry = ref("");
    const add = () => { const v = entry.value.trim(); if (v && !props.list.includes(v)) props.list.push(v); entry.value = ""; };
    return { entry, add };
  },
  template: `<div class="stack" style="gap:7px">
    <div class="chips" v-if="list.length"><span class="chip" v-for="(t, i) in list" :key="i + ':' + t">{{ t }}
      <button @click="list.splice(i, 1)" title="Remove"><Icon name="X" :size="13"/></button></span></div>
    <div class="row nowrap"><input class="input" style="max-width: 240px" v-model="entry" :placeholder="placeholder" @keydown.enter.prevent="add">
      <button class="btn sm" :disabled="!entry.trim()" @click="add"><Icon name="Plus" :size="14"/>Add</button></div></div>`,
};

// Next meeting's kinds: every built-in one present, and the chip colours saved before kinds moved into them.
const OLD_COLOUR_KEYS = { Export: "export", Consult: "consult", Review: "review", other: "other", meeting: "meeting" };
function fillKinds(w, defs) {
  const fresh = !Array.isArray(w.kinds);
  if (fresh) w.kinds = [];
  for (const d of defs) {
    let k = w.kinds.find((x) => x.id === d.id);
    if (!k) {
      k = clone(d);
      const old = fresh && w.colors && w.colors[OLD_COLOUR_KEYS[d.id]];
      if (old) k.color = old;
      w.kinds.push(k);
    }
    for (const [f, v] of Object.entries(d)) if (k[f] === undefined) k[f] = clone(v);
  }
  for (const k of w.kinds) if (/^k\d{1,4}$/.test(k.id)) {
    for (const [f, v] of Object.entries({ name: "", words: [], label: "", short: "", icon: "", look: "chip", color: "#5a5a5a", text: "" }))
      if (k[f] === undefined) k[f] = clone(v);
  }
  if (w.colors) {
    for (const key of Object.values(OLD_COLOUR_KEYS)) delete w.colors[key];
    if (!Object.keys(w.colors).length) delete w.colors;
  }
}

// A pixel icon from its rows ("#" lit), as crisp squares. ``rows`` can also be a colour icon, {rows, palette}:
// letters drawn in the palette's colours ("." clear).
const PixIcon = {
  props: { rows: [Array, Object], color: { type: String, default: "#ebebeb" }, px: { type: Number, default: 3 } },
  setup(props) {
    const lines = computed(() => (Array.isArray(props.rows) ? props.rows : props.rows.rows));
    const fill = (ch) => (Array.isArray(props.rows) ? (ch === "#" ? props.color : null) : props.rows.palette[ch] || null);
    return { lines, fill };
  },
  template: `<svg :width="lines[0].length * px" :height="lines.length * px" style="display:block; shape-rendering:crispEdges">
    <template v-for="(r, y) in lines" :key="y"><rect v-for="(ch, x) in r" v-show="fill(ch)" :key="x" :x="x * px" :y="y * px" :width="px - 0.5" :height="px - 0.5" :fill="fill(ch) || 'none'"/></template></svg>`,
};

// A chip as the bar draws it, roughly (the exact one is the picture above the list).
const KindChip = {
  components: { PixIcon },
  props: { k: Object, icons: Object, text: String },
  template: `<span class="row nowrap" style="gap:4px; padding: 2px 6px; border-radius: 3px; font: 600 11px/16px ui-monospace, monospace; min-height: 20px"
      :style="k.look === 'chip' ? {background: k.color, color: k.text || '#ebebeb'} : {color: k.text || '#ebebeb'}">
    <PixIcon v-if="k.icon && icons[k.icon]" :rows="icons[k.icon]" :px="2" :color="k.look === 'chip' ? (k.text || '#ebebeb') : k.color"/>
    <span v-if="text">{{ text }}</span><span v-if="!text && !k.icon" style="width:8px"></span></span>`,
};

// The icon picker: a grid of every icon, and "none".
const IconPick = {
  components: { PixIcon },
  props: { modelValue: String, icons: Object },
  emits: ["update:modelValue"],
  setup() { return { open: ref(false) }; },
  template: `<span style="position:relative; display:inline-block">
    <button type="button" class="btn sm" @click="open = !open" style="min-width: 64px">
      <PixIcon v-if="modelValue && icons[modelValue]" :rows="icons[modelValue]" :px="2"/><span v-else class="faint">No icon</span>
      <Icon name="ChevronDown" :size="13"/></button>
    <div v-if="open" class="dropdown" style="width: 280px; display:grid; grid-template-columns: repeat(6, 1fr); gap: 4px; right:auto">
      <button type="button" class="btn sm ghost" style="grid-column: span 2" :class="{on: !modelValue}" @click="$emit('update:modelValue', ''); open = false">None</button>
      <button type="button" v-for="(rows, name) in icons" :key="name" class="btn sm ghost" :title="name"
              :style="modelValue === name ? {background: 'var(--accent-soft)'} : {}" @click="$emit('update:modelValue', name); open = false">
        <PixIcon :rows="rows" :px="2"/></button>
    </div></span>`,
};

// Next meeting's labels: one row per kind (yours first: they win when a title matches), with a picture of every
// form the bar can draw.
const KindsEditor = {
  components: { KindChip, IconPick, TagList },
  props: { w: Object, meta: Object, look: Object },
  setup(props) {
    const src = ref("");
    const err = ref("");
    let timer, last;
    const draw = async () => {
      try {
        const r = await fetch("/api/status_bar/kinds.png", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ widget: { kinds: props.w.kinds, font: props.w.font, small_font: props.w.small_font, rules: props.w.rules, spacing: props.w.spacing }, style: props.look, scale: 3 }) });
        if (!r.ok) { const d = await r.json().catch(() => ({})); err.value = d.detail || "Preview failed."; return; }
        const url = URL.createObjectURL(await r.blob());
        src.value = url; err.value = "";
        if (last) URL.revokeObjectURL(last);
        last = url;
      } catch { err.value = "Hub unreachable."; }
    };
    watch(() => JSON.stringify([props.w.kinds, props.w.font, props.w.small_font, props.w.rules?.label, props.w.spacing, props.look]), () => { clearTimeout(timer); timer = setTimeout(draw, 200); }, { immediate: true });
    onBeforeUnmount(() => { clearTimeout(timer); if (last) URL.revokeObjectURL(last); });
    const own = computed(() => props.w.kinds.filter((k) => /^k\d{1,4}$/.test(k.id)));
    const builtIn = computed(() => props.w.kinds.filter((k) => !/^k\d{1,4}$/.test(k.id)));
    // going plain, a dark chip colour becomes a lighter one, so the icon still shows on the black bar
    const setLook = (k, v) => {
      if (v === "plain" && k.look === "chip") {
        const n = parseInt(k.color.slice(1), 16), c = [n >> 16, (n >> 8) & 255, n & 255];
        if (Math.max(...c) < 140) k.color = "#" + c.map((x) => Math.round(x + (255 - x) * 0.5).toString(16).padStart(2, "0")).join("");
      }
      k.look = v;
    };
    const ordered = computed(() => [...own.value, ...builtIn.value]);
    const name = (k) => props.meta.kind_names[k.id] || k.name || "Your kind";
    const def = (k) => props.meta.kinds_defaults.find((d) => d.id === k.id);
    const add = () => {
      let n = 1;
      while (props.w.kinds.some((k) => k.id === "k" + n)) n++;
      props.w.kinds.unshift({ id: "k" + n, name: "", words: [], label: "", short: "", icon: "people", look: "chip", color: "#5a3d8a", text: "" });
    };
    const remove = (k) => props.w.kinds.splice(props.w.kinds.indexOf(k), 1);
    const move = (k, d) => {
      const list = own.value, i = list.indexOf(k), j = i + d;
      if (j < 0 || j >= list.length) return;
      const a = props.w.kinds.indexOf(k), b = props.w.kinds.indexOf(list[j]);
      props.w.kinds.splice(a, 1, list[j]); props.w.kinds.splice(b, 1, k);
    };
    const reset = (k) => Object.assign(k, clone(def(k)));
    const changed = (k) => def(k) && ["label", "short", "icon", "look", "color", "text"].some((f) => k[f] !== def(k)[f]);
    const upper = (k, f, v) => { k[f] = v.toUpperCase().slice(0, 12); };
    const otherHint = "Empty: the call type's own name";
    return { src, err, own, ordered, name, add, remove, move, reset, changed, upper, def, otherHint, setLook };
  },
  template: `<div class="stack" style="gap:12px">
    <div class="section-title">Labels</div>
    <div class="led" style="padding:8px; align-self:flex-start; max-width:100%; overflow:auto">
      <img v-if="src && !err" :src="src" alt="Each kind's label as the bar draws it, widest to narrowest" style="display:block; image-rendering:pixelated">
      <div v-else class="faint" style="padding:4px">{{ err || 'Drawing…' }}</div></div>
    <div class="faint" style="font-size:12.5px">Each row above is a kind below, in its forms from widest to narrowest: the bar uses the widest that fits. With an icon, the narrowest is the icon alone. Leave the text empty for an icon (or colour) only.</div>
    <div class="list">
      <div class="list-row" v-for="k in ordered" :key="k.id" style="flex-wrap: wrap; align-items:flex-start; gap:10px">
        <div style="width: 150px; padding-top:4px">
          <input v-if="!def(k)" class="input" v-model="k.name" placeholder="Name, e.g. Standup" style="width:140px">
          <b v-else>{{ name(k) }}</b>
          <div style="margin-top:6px"><KindChip :k="k" :icons="meta.icons" :text="k.label || (k.id === 'other' ? 'INTAKE' : '')"/></div></div>
        <Field label="Text" :hint="k.id === 'other' ? otherHint : ''"><input class="input mono" style="width:110px" :value="k.label" @input="upper(k, 'label', $event.target.value)" maxlength="12"></Field>
        <Field label="Short"><input class="input mono" style="width:70px" :value="k.short" @input="upper(k, 'short', $event.target.value)" maxlength="12"></Field>
        <Field label="Icon"><IconPick v-model="k.icon" :icons="meta.icons"/></Field>
        <Field label="Look"><Seg :modelValue="k.look" @update:modelValue="v => setLook(k, v)" :options="[{value:'chip', label:'Chip'}, {value:'plain', label:'Plain'}]"/></Field>
        <Field :label="k.look === 'chip' ? 'Chip' : 'Icon'"><ColorPick v-model="k.color"/></Field>
        <Field label="Text colour"><div class="row nowrap"><ColorPick :modelValue="k.text || look.text" @update:modelValue="v => k.text = v"/>
          <button v-if="k.text" class="btn sm ghost icon-only" title="The bar's text colour" @click="k.text = ''"><Icon name="RotateCcw" :size="13"/></button></div></Field>
        <Field v-if="!def(k)" label="Titles containing" :hint="k.words.length ? '' : 'Add a word: until then it matches nothing'" style="min-width: 260px"><TagList :list="k.words" placeholder="e.g. standup"/></Field>
        <span class="spacer"></span>
        <div class="row nowrap" style="padding-top: 18px">
          <template v-if="!def(k)">
            <button class="btn sm ghost icon-only" title="Check earlier" @click="move(k, -1)"><Icon name="ArrowUp" :size="14"/></button>
            <button class="btn sm ghost icon-only" title="Check later" @click="move(k, 1)"><Icon name="ArrowDown" :size="14"/></button>
            <button class="btn sm ghost icon-only" title="Remove this kind" @click="remove(k)"><Icon name="X" :size="14"/></button></template>
          <button v-else-if="changed(k)" class="btn sm ghost" @click="reset(k)"><Icon name="RotateCcw" :size="13"/>Standard</button></div>
      </div>
    </div>
    <div class="row"><button class="btn sm" @click="add"><Icon name="Plus" :size="14"/>Add your own kind</button>
      <span class="faint" style="font-size:12.5px">Your kinds match words in the title (1:1, standup, interview…), are checked first, top to bottom, and only change the label: the rules above still decide what counts.</span></div>
  </div>`,
};


// Rooms: which of Home Assistant's rooms show, in what order, with what label and icon. No list saved yet: every
// room shows with the label and icon its name suggests; the first change saves the whole list (an empty one: none).
const RoomsEditor = {
  components: { IconPick, PixIcon },
  props: { w: Object, meta: Object },
  setup(props) {
    const known = computed(() => props.meta.rooms || []);
    const byId = computed(() => Object.fromEntries(known.value.map((r) => [r.id, r])));
    const picked = computed(() => Array.isArray(props.w.rooms));
    // the list the display uses: the saved one, or every room with its automatic label and icon
    const own = () => {
      if (!picked.value) props.w.rooms = known.value.map((r) => ({ id: r.id, label: r.auto_label, icon: r.auto_icon }));
      return props.w.rooms;
    };
    const rows = computed(() => {
      const chosen = picked.value ? props.w.rooms : known.value.map((r) => ({ id: r.id, label: r.auto_label, icon: r.auto_icon }));
      const ids = new Set(chosen.map((r) => r.id));
      return [...chosen.map((r) => ({ r, on: true, data: byId.value[r.id] })),
              ...known.value.filter((k) => !ids.has(k.id)).map((k) => ({ r: { id: k.id, label: k.auto_label, icon: k.auto_icon }, on: false, data: k }))];
    });
    const find = (id) => own().findIndex((r) => r.id === id);
    const toggle = (row) => {
      const list = own(), i = find(row.r.id);
      if (i >= 0) list.splice(i, 1); else list.push({ ...row.r });
    };
    const set = (row, f, v) => {
      const list = own(), i = find(row.r.id);
      if (i < 0) return;
      list[i][f] = f === "label" ? v.toUpperCase().slice(0, props.meta.room_label_max) : v;
    };
    const move = (row, d) => {
      const list = own(), i = find(row.r.id), j = i + d;
      if (i < 0 || j < 0 || j >= list.length) return;
      [list[i], list[j]] = [list[j], list[i]];
    };
    const temp = (d) => d ? `${d.temp.toFixed(1)}°` + (d.setpoint != null ? ` → ${d.setpoint.toFixed(1)}°` : "") : "";
    const fetched = computed(() => {
      const t = props.meta.rooms_fetched;
      return t ? new Date(t * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : "";
    });
    const SPOTS = ["Upstairs left", "Upstairs right", "Downstairs left", "Downstairs right"];
    return { rows, picked, toggle, set, move, temp, fetched, SPOTS, reset: () => { delete props.w.rooms; } };
  },
  template: `<div class="stack" style="gap:12px">
    <div class="section-title">Rooms</div>
    <div class="callout" v-if="!meta.ha_token"><Icon name="KeyRound" :size="15"/>
      <span>The hub needs a Home Assistant token. In Home Assistant: your profile → Security → Long-lived access tokens → Create token, then save it on the server in <span class="mono">~/bigscreen-state/secrets/homeassistant.token</span>. Rooms show here within 2 minutes.</span></div>
    <div class="callout" v-else-if="!rows.length"><Icon name="Hourglass" :size="15"/>No rooms from Home Assistant yet: the Room temperatures job runs every 2 minutes (see Overview).</div>
    <div class="list" v-if="rows.length">
      <div class="list-row" v-for="(row, i) in rows" :key="row.r.id" :style="row.on ? {} : {opacity: .55}" style="flex-wrap: wrap; gap:10px">
        <Toggle :modelValue="row.on" @update:modelValue="toggle(row)"/>
        <span v-if="w.show === 'grid'" class="pill" :class="{accent: row.on && i < 4}" style="width: 92px; text-align:center"
              title="Four in a grid: the first four rooms, in this order">{{ row.on && i < 4 ? SPOTS[i] : 'Not in grid' }}</span>
        <div style="width: 210px; min-width:0"><b class="ellipsis" style="display:block">{{ row.data ? row.data.name : row.r.id }}</b>
          <span class="faint mono" style="font-size:12px">{{ row.data ? temp(row.data) : 'not reported now' }}<span v-if="row.data && row.data.heating" style="color:#ff7a1a"> · heating{{ row.data.heat_pct != null ? ' ' + row.data.heat_pct + '%' : '' }}</span></span></div>
        <template v-if="row.on">
          <Field label="Label" hint="Empty: icon only"><input class="input mono" style="width:100px" :value="row.r.label" :maxlength="meta.room_label_max" @input="set(row, 'label', $event.target.value)"></Field>
          <Field label="Icon"><IconPick :modelValue="row.r.icon" @update:modelValue="v => set(row, 'icon', v)" :icons="meta.room_icons"/></Field>
          <Field label="Outline" hint="1 px round the temperature: a dark colour keeps the digits readable">
            <div class="row nowrap" style="gap:6px">
              <template v-if="row.r.outline"><ColorPick :modelValue="row.r.outline" @update:modelValue="v => set(row, 'outline', v)"/>
                <button class="btn sm ghost icon-only" title="No outline" @click="set(row, 'outline', '')"><Icon name="X" :size="13"/></button></template>
              <button v-else class="btn sm" @click="set(row, 'outline', '#123a80')">Add</button></div></Field>
          <span class="spacer"></span>
          <div class="row nowrap" style="padding-top: 18px">
            <button class="btn sm ghost icon-only" title="Earlier" @click="move(row, -1)"><Icon name="ArrowUp" :size="14"/></button>
            <button class="btn sm ghost icon-only" title="Later" @click="move(row, 1)"><Icon name="ArrowDown" :size="14"/></button></div>
        </template>
      </div>
    </div>
    <div class="row" v-if="rows.length"><span class="faint" style="font-size:12.5px">{{ picked ? 'Your rooms, in this order.' : 'Every room, labelled from its name: change anything to make the list your own.' }}
      <template v-if="fetched"> Temperatures as of {{ fetched }}.</template> In one-at-a-time mode each room shows for the Look card's "Shared slot" time.</span>
      <span class="spacer"></span><button v-if="picked" class="btn sm ghost" @click="reset"><Icon name="RotateCcw" :size="13"/>Every room, automatic labels</button></div>
  </div>`,
};

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

// How Next meeting picks its event: the rules, and beside them the coming events with whether each counts.
const RulesEditor = {
  components: { TagList, KindChip },
  props: { w: Object, meta: Object },
  emits: ["jump"],
  setup(props, { emit }) {
    const r = computed(() => props.w.rules);
    const has = (k) => r.value.include.includes(k);
    const flip = (list, k) => { const i = list.indexOf(k); if (i >= 0) list.splice(i, 1); else list.push(k); };
    const calOn = (c) => !r.value.skip_calendars.includes(c);
    const markerOn = (m) => r.value.markers.includes(m);
    const rows = ref([]);
    const picked = ref(null);
    const err = ref("");
    let timer;
    const load = async () => {
      try {
        const d = await api("/api/status_bar/meetings", { json: { rules: r.value, kinds: props.w.kinds } });
        rows.value = d.events; picked.value = d.picked; err.value = "";
      } catch (e) { err.value = String(e.message || e); }
    };
    watch(() => JSON.stringify([r.value, props.w.kinds]), () => { clearTimeout(timer); timer = setTimeout(load, 250); }, { immediate: true });
    const ival = setInterval(load, 60000);
    onBeforeUnmount(() => { clearInterval(ival); clearTimeout(timer); });
    const when = (t) => { const d = new Date(t * 1000); return `${DAYS[d.getDay()]} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
    const isPicked = (e, i) => picked.value && picked.value.row === i;
    // the client calls panel's markers, and any the rules name that it doesn't (so they can be switched off)
    const markers = computed(() => [...props.meta.markers, ...r.value.markers.filter((m) => !props.meta.markers.includes(m))]);
    const switching = computed({ get: () => r.value.switch_after_min > 0, set: (v) => { r.value.switch_after_min = v ? 10 : 0; } });
    // each event's chip as the bar shows it under the Label setting (display/modules/status_widgets.py)
    const iconOnly = (k) => r.value.label === "icon" && k.icon;
    const textForm = (k) => (r.value.label === "full" || r.value.label === "short") && (k.label || k.short);
    const chipKind = (k) => (textForm(k) ? { ...k, icon: "" } : k);
    const chipText = (k) => (iconOnly(k) ? "" : ["full", "icon_full"].includes(r.value.label) ? k.label || k.short : k.short || k.label);
    return { r, has, flip, calOn, markerOn, markers, rows, picked, err, when, isPicked, switching, chipKind, chipText,
      jumpTo: (e) => emit("jump", e.start - 5) };
  },
  template: `<div class="two-col">
    <div class="stack" style="gap:16px">
      <div class="section-title">What counts</div>
      <div class="chips">
        <span v-for="k in meta.call_types" :key="k" class="chip" :class="{off: !has(k)}" style="cursor:pointer; padding-right:11px" @click="flip(r.include, k)">{{ k }} calls</span>
        <span class="chip" :class="{off: !has('other_calls')}" style="cursor:pointer; padding-right:11px" @click="flip(r.include, 'other_calls')"
              :title="meta.other_call_types.length ? meta.other_call_types.join(', ') : 'Call types the calendar settings add later'">Other call types</span>
        <span class="chip" :class="{off: !has('meetings')}" style="cursor:pointer; padding-right:11px" @click="flip(r.include, 'meetings')">Meetings</span></div>
      <Field v-if="meta.calendars.length > 1" label="Calendars" hint="Events from a calendar that's off never count.">
        <div class="stack" style="gap:6px"><ToggleRow v-for="c in meta.calendars" :key="c" :label="c" :modelValue="calOn(c)" @update:modelValue="flip(r.skip_calendars, c)"/></div></Field>
      <Field label="Skip titles starting with" hint="Process, prep, follow-up and booking blocks by default (the emoji at the start of the title).">
        <TagList :list="r.skip_prefixes" placeholder="e.g. ⚙ or Hold"/></Field>
      <Field label="Skip titles containing" hint="Any case, anywhere in the title."><TagList :list="r.skip_words" placeholder="e.g. lunch"/></Field>
      <Field label="Only titles containing" hint="When there are words here, an event must have one of them to count."><TagList :list="r.only_words" placeholder="e.g. Export"/></Field>
      <Field label="Status markers that take a call off" hint="The client calls panel's markers: a call marked like this isn't shown and doesn't alert.">
        <div class="chips"><span v-for="m in markers" :key="m" class="chip" :class="{off: !markerOn(m)}" style="cursor:pointer; padding-right:11px" @click="flip(r.markers, m)">{{ m }}</span></div></Field>
      <div class="fields">
        <Field label="Events marked free"><Seg v-model="r.free" :options="[{value:'skip', label:'Skip'}, {value:'count', label:'Count'}]"/></Field>
        <Field label="Not accepted yet" hint="Unanswered or maybe"><Seg v-model="r.tentative" :options="[{value:'count', label:'Count'}, {value:'skip', label:'Skip'}]"/></Field>
        <Field label="Video link"><ToggleRow label="Only events with one" v-model="r.video_only"/></Field>
        <Field label="Shortest" hint="0: no limit"><Stepper v-model="r.min_minutes" :min="0" :max="600" :step="5" unit="min"/></Field>
        <Field label="Longest" hint="0: no limit"><Stepper v-model="r.max_minutes" :min="0" :max="1440" :step="15" unit="min"/></Field>
        <Field label="Starting from" hint="Empty: any time"><input class="input" type="time" v-model="r.from"></Field>
        <Field label="Starting before" hint="Empty: any time"><input class="input" type="time" v-model="r.to"></Field>
        <Field label="Look ahead"><Stepper v-model="r.lookahead_days" :min="1" :max="31" unit="days"/></Field>
      </div>
      <div class="section-title">How it shows</div>
      <div class="fields">
        <Field label="While it's on"><Seg v-model="switching" :options="[{value:false, label:'NOW until it ends'}, {value:true, label:'Next one after…'}]"/></Field>
        <Field v-if="switching" label="Minutes in"><Stepper v-model="r.switch_after_min" :min="1" :max="240" unit="min"/></Field>
        <Field label="Weekday"><Seg v-model="r.weekday" :options="[{value:'always', label:'TUE 14:00'}, {value:'not_today', label:'Not today'}, {value:'relative', label:'TODAY / TMRW'}]"/></Field>
        <Field label="Weekday and time"><Seg v-model="r.day_place" :options="[{value:'stacked', label:'Stacked'}, {value:'beside', label:'Side by side'}]"/></Field>
        <Field label="Label" hint="Auto: the widest that fits. Icon needs an icon on the kind (else the short text).">
          <Seg v-model="r.label" :options="[{value:'auto', label:'Auto'}, {value:'full', label:'EXPORT'}, {value:'short', label:'EXP'}, {value:'icon', label:'Icon'}, {value:'icon_full', label:'Icon + EXPORT'}]"/></Field>
        <Field label="Countdown" hint="Hours and minutes to the start, rounded up.">
          <Seg v-model="r.countdown" :options="[{value:'off', label:'Off'}, {value:'beside', label:'TUE 14:00 T-2:15'}, {value:'instead', label:'T-2:15 only'}]"/></Field>
        <Field v-if="r.countdown !== 'off'" label="Countdown from" hint="0: always. Further off, it shows the weekday and time as usual.">
          <Stepper v-model="r.countdown_hours" :min="0" :max="168" unit="h before"/></Field>
        <Field label="Event name" hint="Under the countdown, in whatever room the bar has spare (cut to fit). With no room, it takes turns with the weekday and time.">
          <Seg v-model="r.title" :options="[{value:'off', label:'Off'}, {value:'under', label:'Under the countdown'}]"/></Field>
      </div>
      <div class="section-title">Start alert</div>
      <ToggleRow label="Flash across the whole bar when an event starts" v-model="r.alert.on"/>
      <div class="fields" v-if="r.alert.on">
        <Field label="From"><Stepper v-model="r.alert.before_s" :min="0" :max="600" :step="5" unit="s before"/></Field>
        <Field label="Until"><Stepper v-model="r.alert.after_s" :min="0" :max="1800" :step="10" unit="s after"/></Field>
        <Field label="Fast flashing" hint="20 times a second, then twice"><Stepper v-model="r.alert.burst_s" :min="0" :max="600" :step="5" unit="s"/></Field>
      </div>
      <div class="faint" style="font-size:12.5px">Events with a word from the calendar's "no alert" list still count but never flash.</div>
    </div>
    <div class="stack">
      <div class="section-title">Coming up <span class="faint" style="text-transform:none; letter-spacing:0">(click one to preview its start)</span></div>
      <div class="callout" v-if="err"><Icon name="TriangleAlert" :size="15"/>{{ err }}</div>
      <div class="list" style="max-height: 640px; overflow:auto">
        <div class="list-row" v-for="(e, i) in rows" :key="i + ':' + e.start + e.title" @click="jumpTo(e)" style="cursor:pointer"
             :style="isPicked(e, i) ? {background: 'var(--accent-soft)'} : (e.counts ? {} : {opacity: .5})">
          <span class="mono" style="width: 80px">{{ when(e.start) }}</span>
          <KindChip :k="chipKind(e.shows_as)" :icons="meta.icons" :text="chipText(e.shows_as)"/>
          <span class="ellipsis" style="flex:1; min-width:0">{{ e.title }}</span>
          <span v-if="isPicked(e, i)" class="pill accent">{{ picked.mode === 'next' ? 'Showing' : picked.mode === 'now' ? 'On now' : 'Alert' }}</span>
          <span v-else-if="e.counts" class="pill ok">Counts</span>
          <span v-else class="faint" style="font-size:12px; text-align:right">{{ e.reason }}</span>
        </div>
        <div class="faint" v-if="!rows.length && !err" style="padding: 10px">Nothing in the calendar for the next {{ r.lookahead_days }} days.</div>
      </div>
    </div></div>`,
};

// A font picker: the fonts that fit the bar (``small``: only the small ones), labelled with their height.
const FontSelect = {
  props: { modelValue: String, fonts: Array, small: Boolean, none: String },
  emits: ["update:modelValue"],
  setup(props) {
    const list = computed(() => props.fonts.filter((f) => !props.small || f.small));
    const label = (f) => {
      const dup = props.fonts.filter((g) => g.name === f.name).length > 1;
      return `${dup ? f.path.replace(/\.bdf$/, "") : f.name} · ${f.height} px`;
    };
    return { list, label };
  },
  template: `<select class="input" :value="modelValue || ''" @change="$emit('update:modelValue', $event.target.value)">
    <option v-if="none" value="">{{ none }}</option>
    <option v-for="f in list" :key="f.path" :value="f.path">{{ label(f) }}</option></select>`,
};

// The whole bar's look: fonts, colours, separators and the shared slot's timing.
const LookEditor = {
  components: { FontSelect },
  props: { st: Object, meta: Object },
  setup(props) {
    const reset = () => Object.assign(props.st, clone(props.meta.style_defaults));
    const changed = computed(() => Object.entries(props.meta.style_defaults).some(([k, v]) => props.st[k] !== v));
    const wallFont = computed(() => `The wall's bar font (${(props.meta.bar_font || "5x7").replace(/\.bdf$/, "")})`);
    return { reset, changed, wallFont };
  },
  template: `<div class="stack">
    <div class="fields">
      <Field label="Font" hint="Every label, time and temperature."><FontSelect v-model="st.font" :fonts="meta.fonts" :none="wallFont"/></Field>
      <Field label="Small font" hint="Weekdays, TMRW, compact labels. 7 px or shorter; weather's two lines need 6 px or shorter."><FontSelect v-model="st.small_font" :fonts="meta.fonts" small/></Field>
      <Field label="Text"><ColorPick v-model="st.text"/></Field>
      <Field label="Dim text" hint="Weekdays, city, high/low"><ColorPick v-model="st.dim"/></Field>
      <Field label="Background"><ColorPick v-model="st.background"/></Field>
    </div>
    <div class="fields">
      <Field label="Lines between widgets"><ToggleRow label="Show them" v-model="st.separators"/></Field>
      <Field v-if="st.separators" label="Line colour"><ColorPick v-model="st.separator"/></Field>
      <Field label="Space each side" hint="Between neighbours"><Stepper v-model="st.gap" :min="0" :max="8" unit="px"/></Field>
      <Field label="Line inset" hint="Rows left clear above and below each line"><Stepper v-model="st.line_inset" :min="0" :max="6" unit="px"/></Field>
      <Field label="Left margin" hint="Before the first taskbar widget"><Stepper v-model="st.edge_left" :min="0" :max="40" unit="px"/></Field>
      <Field label="Right margin" hint="After the last tray widget"><Stepper v-model="st.edge_right" :min="0" :max="40" unit="px"/></Field>
      <Field label="Shared slot: each widget" hint="When the bar is full"><Stepper v-model="st.dwell_s" :min="2" :max="60" unit="s"/></Field>
      <Field label="Slide to the next"><Stepper v-model="st.slide_s" :min="0" :max="2" :step="0.25" unit="s"/></Field>
    </div>
    <div class="faint" style="font-size:12.5px">Beside the bar: move the clock, the weekday and the date right / down (negative: left / up). Seen on the wall, not in the preview above.</div>
    <div class="fields">
      <Field label="Clock →"><Stepper v-model="st.clock_x" :min="-8" :max="8" unit="px"/></Field>
      <Field label="Clock ↓"><Stepper v-model="st.clock_y" :min="-3" :max="3" unit="px"/></Field>
      <Field label="Weekday →"><Stepper v-model="st.kanji_x" :min="-8" :max="8" unit="px"/></Field>
      <Field label="Weekday ↓"><Stepper v-model="st.kanji_y" :min="-3" :max="3" unit="px"/></Field>
      <Field label="Date →"><Stepper v-model="st.date_x" :min="-8" :max="8" unit="px"/></Field>
      <Field label="Date ↓"><Stepper v-model="st.date_y" :min="-3" :max="3" unit="px"/></Field>
      <Field label="Idle message ↓"><Stepper v-model="st.idle_y" :min="-4" :max="4" unit="px"/></Field>
    </div>
    <div class="row"><span class="faint" style="font-size:12.5px">Fonts are approved Latin fonts no taller than the 14-px strip, drawn at their own size and centred in it. The preview above shows the result before you save.</span>
      <span class="spacer"></span><button class="btn sm" :disabled="!changed" @click="reset"><Icon name="RotateCcw" :size="14"/>Back to the standard look</button></div>
  </div>`,
};

// One widget's own fonts and colours (empty: the bar's).
const WidgetLook = {
  components: { FontSelect },
  props: { w: Object, meta: Object },
  setup(props) {
    const defs = computed(() => props.meta.types[props.w.type]?.colors || {});
    const get = (k) => (props.w.colors && props.w.colors[k]) || defs.value[k][1];
    const set = (k, v) => {
      if (v.toLowerCase() === defs.value[k][1].toLowerCase()) { if (props.w.colors) clear(k); return; }
      if (!props.w.colors) props.w.colors = {};
      props.w.colors[k] = v;
    };
    const own = (k) => !!(props.w.colors && props.w.colors[k]);
    function clear(k) { delete props.w.colors[k]; if (!Object.keys(props.w.colors).length) delete props.w.colors; }
    // no font pickers for widgets that draw no text
    const texty = computed(() => props.w.type !== "alert_icons" && !(props.w.type === "pickup" && props.w.style === "icons"));
    const setFont = (k, v) => { if (v) props.w[k] = v; else delete props.w[k]; };
    // the space and line between this widget and its right-hand neighbour (unset: the bar's Look)
    const lineAfter = computed({
      get: () => (props.w.line_after === true ? "on" : props.w.line_after === false ? "off" : "bar"),
      set: (v) => { if (v === "bar") delete props.w.line_after; else props.w.line_after = v === "on"; } });
    const ownGap = computed({
      get: () => Number.isInteger(props.w.gap_after),
      set: (v) => { if (v) props.w.gap_after = 3; else delete props.w.gap_after; } });
    // padding, nudges and the gaps inside the widget: unset keys take the standard value (0 / the type's default)
    const box = computed(() => props.meta.box || {});
    const gaps = computed(() => (props.meta.spacing || {})[props.w.type] || {});
    // keys ending "_y" move one part of the widget up or down; the rest are gaps
    const pick = (nudge) => Object.fromEntries(Object.entries(gaps.value).filter(([k]) => k.endsWith("_y") === nudge));
    const innerGaps = computed(() => pick(false));
    const partNudges = computed(() => pick(true));
    const boxGet = (k) => (Number.isInteger(props.w[k]) ? props.w[k] : 0);
    const boxSet = (k, v) => { if (v === 0) delete props.w[k]; else props.w[k] = v; };
    const gapGet = (k) => (props.w.spacing && Number.isInteger(props.w.spacing[k]) ? props.w.spacing[k] : gaps.value[k][0]);
    const gapSet = (k, v) => {
      if (v === gaps.value[k][0]) { if (props.w.spacing) { delete props.w.spacing[k]; if (!Object.keys(props.w.spacing).length) delete props.w.spacing; } return; }
      if (!props.w.spacing) props.w.spacing = {};
      props.w.spacing[k] = v;
    };
    const spacingChanged = computed(() => Object.keys(box.value).some((k) => props.w[k] !== undefined) || !!props.w.spacing);
    const resetSpacing = () => { for (const k of Object.keys(box.value)) delete props.w[k]; delete props.w.spacing; };
    return { defs, get, set, own, clear, setFont, texty, lineAfter, ownGap, box, gaps, boxGet, boxSet, gapGet, gapSet, spacingChanged, resetSpacing, innerGaps, partNudges };
  },
  template: `<div class="stack" style="gap:10px">
    <div class="section-title">Look</div>
    <div class="fields">
      <Field v-if="texty" label="Font"><FontSelect :modelValue="w.font" @update:modelValue="v => setFont('font', v)" :fonts="meta.fonts" none="The bar's font"/></Field>
      <Field v-if="texty" label="Small font"><FontSelect :modelValue="w.small_font" @update:modelValue="v => setFont('small_font', v)" :fonts="meta.fonts" small none="The bar's small font"/></Field>
      <Field v-for="(d, k) in defs" :key="k" :label="d[0]">
        <div class="row nowrap"><ColorPick :modelValue="get(k)" @update:modelValue="v => set(k, v)"/>
          <button v-if="own(k)" class="btn sm ghost icon-only" title="Back to the standard colour" @click="clear(k)"><Icon name="RotateCcw" :size="13"/></button></div></Field>
      <Field label="Line after" hint="Between this widget and the one to its right">
        <Seg v-model="lineAfter" :options="[{value:'bar', label:'Bar\\'s setting'}, {value:'on', label:'Line'}, {value:'off', label:'No line'}]"/></Field>
      <Field label="Space after" hint="Each side of the line, before the next widget">
        <div class="row nowrap" style="gap:8px"><Seg v-model="ownGap" :options="[{value:false, label:'Bar\\'s'}, {value:true, label:'Own'}]"/>
          <Stepper v-if="ownGap" v-model="w.gap_after" :min="0" :max="8" unit="px"/></div></Field>
    </div>
    <div class="row"><div class="section-title">Position and spacing</div><span class="spacer"></span>
      <button class="btn sm ghost" :disabled="!spacingChanged" @click="resetSpacing"><Icon name="RotateCcw" :size="13"/>Standard spacing</button></div>
    <div class="fields">
      <Field v-for="(b, k) in box" :key="k" :label="b[2]" :hint="k.startsWith('nudge') ? 'Moves what it draws, kept inside its box' : 'Extra room inside its box'">
        <Stepper :modelValue="boxGet(k)" @update:modelValue="v => boxSet(k, v)" :min="b[0]" :max="b[1]" unit="px"/></Field>
    </div>
    <div v-if="Object.keys(innerGaps).length" class="fields">
      <Field v-for="(g, k) in innerGaps" :key="k" :label="g[3]">
        <Stepper :modelValue="gapGet(k)" @update:modelValue="v => gapSet(k, v)" :min="g[1]" :max="g[2]" unit="px"/></Field>
    </div>
    <template v-if="Object.keys(partNudges).length">
      <div class="faint" style="font-size:12.5px">Move a part down (or up, below 0). 0 is centred on the clock's digits.</div>
      <div class="fields">
        <Field v-for="(g, k) in partNudges" :key="k" :label="g[3]">
          <Stepper :modelValue="gapGet(k)" @update:modelValue="v => gapSet(k, v)" :min="g[1]" :max="g[2]" unit="px"/></Field>
      </div>
    </template></div>`,
};

// The bar with the page's unsaved settings, drawn on the hub by the display's own code, at a chosen moment.
const DraftPreview = {
  props: { section: Object, at: Number },        // at: a timestamp to show, or null for now
  setup(props) {
    const src = ref("");
    const err = ref("");
    let timer, last, alive = true, busy = false;
    const draw = async () => {
      if (!alive || busy) return;
      busy = true;
      try {
        const body = { section: props.section, scale: 3 };
        if (props.at) body.time = props.at + (Date.now() / 1000 - started);
        const r = await fetch("/api/status_bar/preview.png", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        if (r.ok) {
          const url = URL.createObjectURL(await r.blob());
          src.value = url;
          if (last) URL.revokeObjectURL(last);
          last = url; err.value = "";
        } else { const d = await r.json().catch(() => ({})); err.value = d.detail || "Preview failed."; }
      } catch { err.value = "Hub unreachable."; }
      busy = false;
    };
    let started = Date.now() / 1000;
    watch(() => props.at, () => { started = Date.now() / 1000; draw(); });
    watch(() => JSON.stringify(props.section), () => draw(), { immediate: true });
    const loop = () => { if (!alive) return; if (!document.hidden) draw(); timer = setTimeout(loop, document.hidden ? 2000 : 500); };
    onMounted(loop);
    onBeforeUnmount(() => { alive = false; clearTimeout(timer); if (last) URL.revokeObjectURL(last); });
    return { src, err };
  },
  template: `<div class="led" style="padding:8px">
    <img v-if="src && !err" :src="src" alt="The status bar with these settings" style="display:block; width:100%; image-rendering:pixelated">
    <div v-else class="placeholder" style="aspect-ratio: 278 / 16; padding: 4px">{{ err || 'Drawing…' }}</div></div>`,
};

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
  components: { StripView, DraftPreview, RulesEditor, LookEditor, WidgetLook, KindsEditor, RoomsEditor },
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

    const open = ref("next_meeting");
    const at = ref(null);                       // the preview's moment (null: now)
    const atLabel = ref("Now");
    const jump = (t, label) => { at.value = t; atLabel.value = label; };
    const jumpEvent = (t) => jump(t, new Date((t + 5) * 1000).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" }) + " start");
    const eveningTime = () => { const d = new Date(); d.setHours(17, 30, 0, 0); if (d < new Date()) d.setDate(d.getDate() + 1); return d.getTime() / 1000; };
    const morningTime = () => { const d = new Date(); d.setDate(d.getDate() + 1); d.setHours(8, 0, 0, 0); return d.getTime() / 1000; };
    return { open, at, atLabel, jump, jumpEvent, eveningTime, morningTime, meta, sb, upcoming, past, last, runsOutSoon, weekday, toggleBin, newDate, canAdd, addDate, addWeek, removePast,
      BIN_STYLE, today, live: computed(() => store.display?.status) };
  },
  template: `<div class="page">
    <div class="page-head"><div class="grow"><h1>Status bar</h1><p>The strip between the clock and the date. Widgets sit side by side like a taskbar: taskbar widgets from the left, tray widgets from the right. Order is priority: when the bar is full, the ones lower down switch to a compact form first, then take turns in one slot, and any that still don't fit are left out. A widget with nothing to show takes no room.</p></div></div>

    <div class="card sticky" style="z-index: 5"><div class="card-head"><span class="live">LIVE</span><h3>On the wall now</h3></div>
      <div class="card-body stack"><StripView/>
        <template v-if="sb">
        <div class="row"><b style="font-size:13px">With your changes</b><span class="pill accent">{{ atLabel }}</span><span class="spacer"></span>
          <button class="btn sm" @click="jump(null, 'Now')">Now</button>
          <button class="btn sm" @click="jump(eveningTime(), 'Evening 17:30')">This evening</button>
          <button class="btn sm" @click="jump(morningTime(), 'Tomorrow 08:00')">Tomorrow morning</button></div>
        <DraftPreview :section="sb" :at="at"/>
        <div class="faint" style="font-size:12.5px">Drawn by the hub with the display's own code and today's data, before you save. Alert icons and the Pi's own health only show on the wall. Click an event under Next meeting to see its start.</div>
        </template></div></div>

    <template v-if="sb">
    <div class="card"><div class="card-head"><Icon name="PanelBottom" :size="16"/><h3>Widgets</h3></div>
      <div class="list" v-sortable="{ list: sb.widgets, handle: '.handle' }">
        <div v-for="w in sb.widgets" :key="w.type" style="border-bottom: 1px solid var(--line)">
          <div class="list-row" style="border:none">
            <span class="handle"><Icon name="GripVertical" :size="16"/></span>
            <Toggle :modelValue="w.on !== false" @update:modelValue="v => w.on = v"/>
            <div style="flex:1; min-width: 220px; cursor:pointer" @click="open = open === w.type ? null : w.type"><b>{{ meta.types[w.type]?.name || w.type }}</b>
              <div class="faint" style="font-size:12.5px">{{ meta.types[w.type]?.about }}</div></div>
            <span v-if="meta.types[w.type]?.fills" class="faint" style="font-size:12.5px; width: 140px; text-align:right">Fills the free room</span>
            <Seg v-else :modelValue="w.place || 'taskbar'" @update:modelValue="v => w.place = v"
                 :options="[{value: 'taskbar', label: 'Taskbar'}, {value: 'tray', label: 'Tray'}]"/>
            <button class="btn sm ghost" @click="open = open === w.type ? null : w.type">
              <Icon :name="open === w.type ? 'ChevronUp' : 'SlidersHorizontal'" :size="14"/>{{ open === w.type ? 'Close' : 'Settings' }}</button>
          </div>
          <div v-if="open === w.type" class="card-body stack" style="padding-top: 4px; padding-left: 58px">
            <div class="fields" v-if="Object.keys(meta.types[w.type]?.options || {}).length">
              <Field v-for="(o, k) in meta.types[w.type].options" :key="k" :label="o.label">
                <select class="input" v-model="w[k]"><option v-for="c in o.choices" :key="c[0]" :value="c[0]">{{ c[1] }}</option></select></Field></div>
            <RulesEditor v-if="meta.types[w.type]?.rules" :w="w" :meta="meta" @jump="jumpEvent"/>
            <KindsEditor v-if="meta.types[w.type]?.kinds" :w="w" :meta="meta" :look="sb.style"/>
            <RoomsEditor v-if="meta.types[w.type]?.rooms" :w="w" :meta="meta"/>
            <WidgetLook :w="w" :meta="meta"/>
          </div>
        </div>
      </div></div>

    <div class="card"><div class="card-head"><Icon name="Palette" :size="16"/><h3>Look</h3></div>
      <div class="card-body"><LookEditor :st="sb.style" :meta="meta"/></div></div>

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
