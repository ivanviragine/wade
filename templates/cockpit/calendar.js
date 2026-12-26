// Connect the primary Google calendar, so that suggestions fit the time between meetings.
import {action, div, el, group, icon, link, muted, span, status, subhead, tag} from "./dom.js";
import {begin, load} from "./launch.js";
import {state} from "./state.js";
import {capacity} from "./today.js";

const personal = "https://console.cloud.google.com/auth/overview/personal";
const library = "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com";
const clients = "https://console.cloud.google.com/auth/clients";

// Any action that ends redraws the page. The chosen file stays until it has connected a calendar.
let file = null;

export function calendarPage() {
  const body = div("", muted("Checking the connection…"));
  load(body, "calendar", {action: "read"}, panel => {
    if (!panel.saved) return connect(panel.problem);
    file = null;
    return saved();
  });
  return body;
}

function saved() {
  const {availability} = state.data;
  const output = status();
  const change = name => begin("calendar", {action: name}, form, output);
  const broken = availability.state === "unavailable";
  const again = action(broken ? "primary" : "secondary", () => change("reconnect"), icon("refresh"), "Reconnect");
  again.disabled = state.data.offline;
  const form = el("fieldset", "plan-fields", div("actions", again,
    action("secondary", () => change("disconnect"), icon("close"), "Disconnect")));
  return [div("layout",
    el("section", "panel panel-body", div("between", subhead("time", "Google Calendar"),
      tag(broken ? "Not answering" : "Connected", broken ? "amber" : "teal")),
    muted(state.data.offline ? "WADE is offline. You can disconnect here. To reconnect, run wade ui online."
      : broken ? "Google did not confirm your free time. Its permission may have ended. Reconnect with the same client."
      : "WADE reads when your primary calendar is busy, and suggests work that fits in between. It stores no meetings."),
    form, output),
    el("aside", "rail", capacity(false)))];
}

function connect(problem) {
  const output = status();
  const chosen = span("muted");
  const input = el("input", "sr");
  input.type = "file";
  input.accept = ".json,application/json";
  input.id = "client-file";
  const pick = el("label", "secondary file", icon("plans"), "Choose file");
  pick.htmlFor = input.id;
  const show = () => {
    chosen.textContent = file ? file.name : "No file chosen";
    send.disabled = !file || state.data.offline;
  };
  input.onchange = () => {
    file = input.files[0] || null;
    output.textContent = "";
    show();
  };
  const send = action("primary", async () => {
    await begin("calendar", {action: "connect", file: (await file.text()).slice(0, 20_000)}, form, output);
  }, icon("arrow"), "Connect");
  show();
  const step = (number, title, ...content) => el("li", "", span("mark", String(number)), div("", el("strong", "", title), ...content));
  const form = el("fieldset", "plan-fields", el("ol", "steps setup-steps",
    step(1, "Create your own Google client", muted("Choose Desktop app and download its file. Google offers that file only once."),
      link("Open Google Cloud", personal)),
    step(2, "Turn on the Calendar API", muted("Use the project from step 1."), link("Open the Calendar API", library)),
    step(3, "Choose the file you downloaded", div("file-row", input, pick, chosen), div("actions", send))));
  return [div("layout",
    el("section", "panel panel-body", subhead("time", "Connect Google Calendar"),
      problem && el("p", "gap", problem),
      state.data.offline && el("p", "gap", "Run wade ui online to connect a calendar."), form, output,
      el("details", "", el("summary", "", "Already have a Google Cloud project?"),
        muted("Create a Desktop app client there. An app that Google lists as in testing needs your account as a test "
          + "user, and its permission ends after seven days."), link("Open your clients", clients))),
    el("aside", "rail", el("section", "panel panel-body", subhead("check", "What WADE can see"),
      group("Reads", muted("When you are busy today, in your primary calendar.")),
      group("Never reads", muted("Titles, guests, places or other calendars.")),
      group("Keeps", muted("Your client and its permission, in a private file on this computer. No meetings.")))))];
}
