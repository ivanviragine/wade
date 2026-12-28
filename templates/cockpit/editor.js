// Take a branch or its folder to the tools where the developer works.
import {request} from "./api.js";
import {action, copyButton, div, el, icon, muted} from "./dom.js";

let editors;

export function takeAway(project, folder, branch) {
  const said = muted("");
  said.setAttribute("role", "status");
  const open = div("open-in");
  editors ||= request("read", {action: "editors"});
  editors.then(({installed, chosen}) => {
    if (!installed.length) return;
    const named = id => installed.find(editor => editor.id === id) || installed[0];
    let current = named(chosen);
    const text = el("span", "", "Open in " + current.name);
    const button = action("secondary", async () => {
      button.disabled = true;
      try {
        said.textContent = (await request("read", {action: "open", project, folder, editor: current.id})).message;
      } catch (error) {
        said.textContent = error.cause === "workflow" ? error.message : "Could not open the folder.";
      } finally {
        button.disabled = false;
      }
    }, icon("open"), text);
    open.append(button);
    if (installed.length < 2) return;
    const list = el("select", "", ...installed.map(({id, name}) => new Option(name, id)));
    list.setAttribute("aria-label", "Editor");
    list.value = current.id;
    list.onchange = () => {
      current = named(list.value);
      text.textContent = "Open in " + current.name;
      button.click();
    };
    open.append(list, icon("right"));
  }, () => { editors = null; });
  return div("take-away", open, branch && copyButton(branch, "Copy branch"), copyButton(folder, "Copy folder"), said);
}
