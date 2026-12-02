import { ref, computed, watch, onMounted, onBeforeUnmount } from "vue";
import { store, api, seed, same, toast, ago } from "../core.js";

const PATH = ["modules", "calendar", "event_processing", "exclude_events_containing"];

export const Calendar = {
  setup() {
    const words = computed(() => seed(PATH, []));
    const entry = ref("");
    const hidden = ref({});
    // The counts come from the last fetch, so they describe the saved list, not unsaved edits.
    const load = async () => { try { hidden.value = await api("/api/calendar/blocked"); } catch {} };
    let t;
    onMounted(() => { load(); t = setInterval(load, 10000); });
    onBeforeUnmount(() => clearInterval(t));

    const savedWords = computed(() => PATH.reduce((o, k) => (o == null ? o : o[k]), store.saved) || []);
    const unsaved = computed(() => !same(words.value, savedWords.value));
    // a number once the word has been through a fetch; "new" until saved, "…" until that fetch lands
    const count = (w) => (!savedWords.value.includes(w) ? "new" : hidden.value.words?.[w] ?? "…");
    watch(() => store.saved?.revision, () => { for (const ms of [3000, 8000]) setTimeout(load, ms); });
    const add = () => {
      const w = entry.value.trim();
      if (!w) return;
      if (words.value.some((x) => String(x).trim().toLowerCase() === w.toLowerCase())) { toast(`“${w}” is already blocked`, "bad"); return; }
      words.value.push(w);
      entry.value = "";
    };
    const job = computed(() => store.status?.jobs?.calendar);
    return { words, entry, add, count, unsaved, hidden, job, ago };
  },
  template: `<div class="page">
    <div class="page-head"><div class="grow"><h1>Calendar</h1><p>Events come from Google Calendar every minute or two. Blocked events are dropped on the server, so the calendar, the client call lists and the rotation rules never see them.</p></div>
      <span class="pill" v-if="job" :class="job.health === 'ok' ? 'ok' : 'bad'">{{ job.message || job.health }}</span></div>

    <div class="card"><div class="card-head"><Icon name="EyeOff" :size="16"/><h3>Blocked words</h3>
        <span class="pill">{{ words.length }}</span></div>
      <div class="card-body stack">
        <div class="row nowrap">
          <input class="input" style="max-width: 320px" v-model="entry" placeholder="e.g. hackathon" @keydown.enter.prevent="add">
          <button class="btn" :disabled="!entry.trim()" @click="add"><Icon name="Plus" :size="15"/>Block</button>
        </div>
        <div class="chips" v-if="words.length">
          <span class="chip" v-for="(w, i) in words" :key="i + ':' + w">{{ w }}
            <span class="faint mono" v-if="typeof count(w) === 'number'" :title="count(w) + ' events hidden at the last fetch'">{{ count(w) }}</span>
            <span class="faint" v-else>{{ count(w) }}</span>
            <button @click="words.splice(i, 1)" title="Stop blocking this"><Icon name="X" :size="13"/></button></span>
        </div>
        <div class="faint" v-else>Nothing is blocked.</div>
        <div class="faint" style="font-size:12.5px">An event is ignored when its title contains one of these, anywhere in the title and in any case: “hack” also blocks “Hackathon planning”. The number is how many events each word hid at the last fetch (30 days back and ahead).
          <span v-if="unsaved"> Save to apply; the calendar is fetched again straight away.</span></div>
      </div></div>
  </div>`,
};
