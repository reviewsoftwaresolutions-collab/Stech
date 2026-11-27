"use strict";

const $app = document.getElementById("app");
const state = { user: null, view: "", name: "Stech", lastClass: null };
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const WEEK = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const ST = [["present", "Present"], ["absent", "Absent"], ["late", "Late"]];
const LEAVE = ["leave", "Leave"];
let deferredInstallPrompt = null;
let appInstalled = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const VERSES = [
  { ar: "وَقُل رَّبِّ زِدْنِي عِلْمًا", en: "And say: My Lord, increase me in knowledge.", ref: "Surah Ta-Ha 20:114" },
  { ar: "إِنَّ مَعَ الْعُسْرِ يُسْرًا", en: "Indeed, with hardship comes ease.", ref: "Surah Ash-Sharh 94:6" },
  { ar: "فَاذْكُرُونِي أَذْكُرْكُمْ", en: "So remember Me; I will remember you.", ref: "Surah Al-Baqarah 2:152" },
  { ar: "هَلْ يَسْتَوِي الَّذِينَ يَعْلَمُونَ وَالَّذِينَ لَا يَعْلَمُونَ", en: "Are those who know equal to those who do not know?", ref: "Surah Az-Zumar 39:9" },
  { ar: "إِنَّ اللَّهَ مَعَ الصَّابِرِينَ", en: "Indeed, Allah is with the patient.", ref: "Surah Al-Baqarah 2:153" },
  { ar: "اقْرَأْ بِاسْمِ رَبِّكَ الَّذِي خَلَقَ", en: "Read in the name of your Lord who created.", ref: "Surah Al-Alaq 96:1" },
];
const pick = (a) => a[Math.floor(Math.random() * a.length)];

/* ---------- helpers ---------- */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && !k.includes("-") && k !== "role") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
function localISO(d = new Date()) {
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}
function toast(msg, isErr) {
  const t = h("div", { class: "toast" + (isErr ? " err" : "") }, msg);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), 3500);
}
async function requestAppInstall() {
  if (appInstalled) {
    toast("The app is already installed.");
    return;
  }
  if (deferredInstallPrompt) {
    const prompt = deferredInstallPrompt;
    deferredInstallPrompt = null;
    await prompt.prompt();
    const choice = await prompt.userChoice;
    toast(choice.outcome === "accepted" ? "App installed." : "Installation was canceled.");
    return;
  }
  if (!window.isSecureContext) {
    toast("App installation requires HTTPS or localhost.", true);
    return;
  }
  if (/iphone|ipad|ipod/i.test(navigator.userAgent) && !navigator.standalone) {
    toast("To install, tap Share in Safari, then choose Add to Home Screen.");
    return;
  }
  toast("Open your browser menu and choose Install app or Add to Home Screen.");
}
function appInstallButton() {
  const button = h("button", {
    type: "button", class: "btn small install-button", "data-install-app": true,
    onclick: requestAppInstall,
  }, "Install app");
  button.hidden = appInstalled;
  return button;
}
window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  deferredInstallPrompt = event;
});
window.addEventListener("appinstalled", () => {
  appInstalled = true;
  deferredInstallPrompt = null;
  document.querySelectorAll("[data-install-app]").forEach((button) => { button.hidden = true; });
});
async function api(path, opts = {}) {
  let res;
  try {
    res = await fetch("/api" + path, {
      method: opts.method || "GET",
      headers: { "Content-Type": "application/json", "X-Requested-With": "fetch" },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      credentials: "same-origin",
    });
  } catch {
    throw new Error("Cannot reach the server. Check your internet and try again.");
  }
  let data = {};
  try { data = await res.json(); } catch { /* empty body */ }
  if (res.status === 401 && state.user) {
    state.user = null;
    render();
    toast("Your session ended. Please sign in again.", true);
  }
  if (!res.ok) throw new Error(data.error || "Something went wrong. Please try again.");
  return data;
}
function select(options, value, attrs) {
  const s = h("select", attrs, options.map(([v, l]) => h("option", { value: v }, l)));
  if (s.multiple && Array.isArray(value)) {
    const selected = new Set(value.map(String));
    Array.from(s.options).forEach((option) => { option.selected = selected.has(option.value); });
  } else if (value != null) s.value = String(value);
  return s;
}
const field = (label, input, hint) => h("label", { class: "field" }, h("span", {}, label), input, hint ? h("small", {}, hint) : null);
const empty = (title, msg) => h("div", { class: "empty card" }, h("h3", {}, title), h("p", {}, msg));
const errBox = (e) => h("p", { class: "form-error", role: "alert" }, e.message || String(e));
const verseStrip = () => { const v = pick(VERSES); return h("div", { class: "verse-strip" }, h("p", { class: "ar", lang: "ar" }, v.ar), h("small", {}, `${v.en} — ${v.ref}`)); };

function table(cols, rows) {
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c.label)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, cols.map((c) =>
      h("td", { "data-label": c.label, class: c.actions ? "actions" : "" }, c.render(r))))))));
}

function modal(title, fields, init, onSave) {
  const dlg = h("dialog", { class: "dlg" });
  const err = h("p", { class: "form-error", role: "alert" });
  const inputs = {};
  const save = h("button", { type: "submit", class: "btn" }, "Save");
  const form = h("form", { novalidate: false },
    h("h3", {}, title),
    fields.map((f) => {
      const input = f.type === "select"
        ? select(f.options, init[f.name] ?? "")
        : f.type === "multiselect"
        ? select(f.options, init[f.name] ?? [], { multiple: true, size: Math.min(Math.max(f.options.length, 3), 7) })
        : h("input", { type: f.type || "text", required: !!f.required, value: init[f.name] ?? "", autocomplete: "off", maxLength: f.max || 80, max: f.maxDate });
      inputs[f.name] = input;
      return field(f.label, input, f.hint);
    }),
    err,
    h("div", { class: "dlg-actions" }, h("button", { type: "button", class: "btn ghost", onclick: () => dlg.close() }, "Cancel"), save));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    save.disabled = true; err.textContent = "";
    const vals = {};
    for (const k in inputs) {
      vals[k] = inputs[k].multiple
        ? Array.from(inputs[k].selectedOptions, (option) => option.value)
        : inputs[k].value;
    }
    try { await onSave(vals); dlg.close(); } catch (ex) { err.textContent = ex.message; } finally { save.disabled = false; }
  });
  dlg.append(form);
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}

function confirmAdminPassword(title, hint, onSave) {
  modal(title, [
    { name: "admin_password", label: "Admin password", type: "password", required: true, max: 100, hint },
  ], {}, onSave);
}

/* ---------- login ---------- */
function renderLogin() {
  let role = null;
  const v = pick(VERSES);
  const loginFlow = h("div", { class: "login-flow" });
  const form = h("form", { autocomplete: "off" });
  const msg = h("p", { class: "form-error", role: "alert" });

  function draw() {
    if (!role) {
      loginFlow.replaceChildren(
        h("h2", {}, "Choose your account type"),
        h("div", { class: "login-role-options", role: "group", "aria-label": "Choose account type" },
          ...[["student", "Student"], ["teacher", "Teacher"], ["admin", "Admin"]].map(([r, label]) =>
            h("button", {
              type: "button",
              class: "btn ghost login-role-option",
              onclick: () => { role = r; msg.textContent = ""; draw(); },
            }, label))));
      return;
    }
    const cfg = {
      student: { user: "Student name", pass: "Date of birth", hint: "Type it as DDMMYYYY, for example 15082012", ph: "DDMMYYYY", max: 80 },
      teacher: { user: "Teacher ID", pass: "Password", hint: "Your ID and password come from the admin" },
      admin: { pass: "Admin password" },
    }[role];
    const u = cfg.user ? h("input", { type: "text", required: true, autocomplete: "username", maxLength: cfg.max || 40 }) : null;
    const p = h("input", { type: "password", required: true, autocomplete: "current-password", maxLength: 100, placeholder: cfg.ph || "", inputMode: role === "student" ? "numeric" : "text" });
    const show = h("button", { type: "button", class: "btn ghost", onclick: () => { p.type = p.type === "password" ? "text" : "password"; show.textContent = p.type === "password" ? "Show" : "Hide"; } }, "Show");
    const go = h("button", { type: "submit", class: "btn" }, "Sign in");
    form.replaceChildren(
      h("button", {
        type: "button",
        class: "btn ghost login-back",
        onclick: () => { role = null; msg.textContent = ""; draw(); },
      }, "Back"),
      u ? field(cfg.user, u) : null,
      h("label", { class: "field" }, h("span", {}, cfg.pass), h("div", { class: "pw-row" }, p, show), cfg.hint ? h("small", {}, cfg.hint) : null),
      msg, go);
    form.onsubmit = async (e) => {
      e.preventDefault(); go.disabled = true; msg.textContent = "";
      try {
        const r = await api("/login", { method: "POST", body: { role, username: u ? u.value : "", password: p.value } });
        state.user = r.user; state.view = ""; render();
      } catch (ex) { msg.textContent = ex.message; } finally { go.disabled = false; }
    };
    loginFlow.replaceChildren(form);
  }
  draw();
  $app.replaceChildren(h("div", { class: "login" },
    h("section", { class: "verse-panel" }, h("p", { class: "ar", lang: "ar" }, v.ar), h("p", { class: "tr" }, v.en), h("p", { class: "ref" }, v.ref)),
    h("section", { class: "login-card" },
      h("div", { class: "brand-line" }, h("img", { class: "brand-logo", src: "/logo.png", alt: "Stech crest" }), h("div", {}, h("h1", {}, state.name), h("small", { class: "muted" }, "Sign in to continue"))),
      h("div", { class: "login-install" }, appInstallButton()),
      loginFlow)));
}

/* ---------- shell ---------- */
const NAV = {
  admin: [["overview", "Overview"], ["students", "Students"], ["teachers", "Teachers"], ["classes", "Classes"], ["attendance", "Attendance"], ["reports", "Reports"], ["messages", "Messages"]],
  teacher: [["attendance", "Take attendance"], ["messages", "Messages"]],
  student: [["report", "My attendance"], ["messages", "Messages"]],
};
const VIEWS = {
  admin: { overview: viewOverview, students: viewStudents, teachers: viewTeachers, classes: viewClasses, attendance: viewAttendance, reports: viewReports, messages: viewMessages },
  teacher: { attendance: viewAttendance, messages: viewMessages },
  student: { report: viewStudent, messages: viewMessages },
};

function render() {
  if (!state.user) return renderLogin();
  const u = state.user;
  const nav = NAV[u.role];
  if (!nav.some((n) => n[0] === state.view)) state.view = nav[0][0];
  const main = h("main", { class: "main", id: "main" });
  $app.replaceChildren(
    h("header", { class: "topbar" },
      h("div", { class: "brand-line" }, h("img", { class: "brand-logo", src: "/logo.png", alt: "Stech crest" }),
        h("div", {}, h("strong", {}, state.name), h("small", {}, `${u.name} · ${u.role[0].toUpperCase() + u.role.slice(1)}`))),
      h("div", { class: "topbar-actions" },
        appInstallButton(),
        h("button", { class: "btn small", onclick: async () => {
        try { await api("/logout", { method: "POST" }); state.user = null; render(); }
        catch (e) { toast(e.message, true); }
        } }, "Sign out"))),
    nav.length > 1 ? h("nav", { class: "nav", "aria-label": "Main" }, nav.map(([k, l]) =>
      h("button", { "aria-current": k === state.view ? "page" : null, onclick: () => { state.view = k; render(); } }, l))) : null,
    main);
  main.append(h("p", { class: "muted" }, "Loading…"));
  Promise.resolve(VIEWS[u.role][state.view](main)).catch((e) => main.replaceChildren(errBox(e)));
}

/* ---------- admin: overview ---------- */
async function viewOverview(box) {
  const s = await api("/stats?date=" + localISO());
  const marked = s.today.filter((t) => t.marked_by).length;
  box.replaceChildren(
    h("h2", {}, "Today at a glance"),
    h("p", { class: "muted" }, new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" })),
    h("div", { class: "tiles" },
      tile(s.students, "Students"), tile(s.teachers, "Teachers"), tile(s.classes, "Classes"), tile(`${marked}/${s.classes}`, "Classes marked today", marked === s.classes && s.classes ? "ok" : "warn")),
    h("h3", {}, "Today's attendance by class"),
    s.today.length ? table(
      [{ label: "Class", render: (r) => r.name },
       { label: "Status", render: (r) => r.marked_by ? h("span", { class: "badge present" }, `Marked by ${r.marked_by}`) : h("span", { class: "badge none" }, "Not marked yet") },
       { label: "Present", render: (r) => r.marked_by ? r.present : "–" },
       { label: "Late", render: (r) => r.marked_by ? r.late : "–" },
       { label: "Absent", render: (r) => r.marked_by ? r.absent : "–" },
       { label: "Leave", render: (r) => r.marked_by ? r.leave : "–" }], s.today)
      : empty("No classes yet", "Open the Classes tab to add your first class."));
}
const tile = (n, l, cls = "") => h("div", { class: "tile " + cls }, h("b", {}, n), h("span", {}, l));

/* ---------- admin: students ---------- */
async function viewStudents(box) {
  const PAGE_SIZE = 50;
  const [classes, studentPage] = await Promise.all([
    api("/classes"),
    api(`/students?page=1&limit=${PAGE_SIZE}`),
  ]);
  if (!Array.isArray(classes)) throw new Error("Unable to load classes. Please refresh and try again.");
  const allStudents = Array.isArray(studentPage) ? studentPage : null;
  if (!allStudents && (!studentPage || !Array.isArray(studentPage.items) || !Number.isInteger(studentPage.total))) {
    throw new Error("Unable to load students. Please refresh and try again.");
  }
  const clsOpts = classes.map((c) => [c.id, c.name]);
  let q = "", cf = "", page = 1;
  let total = allStudents ? allStudents.length : studentPage.total;
  let students = allStudents ? allStudents.slice(0, PAGE_SIZE) : studentPage.items;
  let searchTimer;
  const list = h("div");
  const pager = h("div", { class: "pagination" });
  const heading = h("h2", {}, `Students (${total})`);
  const search = h("input", {
    type: "search",
    placeholder: "Search by name or admission no.",
    "aria-label": "Search students",
    oninput: () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        q = search.value.trim();
        page = 1;
        loadStudents();
      }, 180);
    },
  });
  const cSel = select([["", "All classes"], ...clsOpts], "", {
    "aria-label": "Filter by class",
    onchange: () => { cf = cSel.value; page = 1; loadStudents(); },
  });
  const fields = [
    { name: "admission_no", label: "Admission number", required: true, max: 30 },
    { name: "name", label: "Student name", required: true },
    { name: "father_name", label: "Father name (optional)", max: 80 },
    { name: "mother_name", label: "Mother name (optional)", max: 80 },
    { name: "occupation", label: "Occupation (optional)", max: 80 },
    { name: "dob", label: "Date of birth", type: "date", required: true, maxDate: localISO(), hint: "The student's password is this date as DDMMYYYY." },
    { name: "class_id", label: "Class", type: "select", options: clsOpts },
    { name: "roll_no", label: "Roll number", type: "number", max: 5 },
    { name: "guardian_phone", label: "Guardian phone (optional)", type: "tel", max: 20 },
  ];
  const add = () => {
    if (!classes.length) return toast("Add a class first.", true);
    modal("Add student", fields, { class_id: classes[0].id }, async (v) => { await api("/students", { method: "POST", body: v }); toast("Student added"); viewStudents(box); });
  };
  async function loadStudents() {
    if (allStudents) {
      const needle = q.toLocaleLowerCase();
      const filtered = allStudents.filter((student) =>
        (!cf || String(student.class_id) === cf) &&
        (!needle || [student.name, student.admission_no, student.father_name, student.mother_name, student.occupation]
          .some((value) => String(value || "").toLocaleLowerCase().includes(needle))));
      total = filtered.length;
      students = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
      paint();
      return;
    }
    const params = new URLSearchParams({ page: String(page), limit: String(PAGE_SIZE) });
    if (cf) params.set("class_id", cf);
    if (q) params.set("search", q);
    list.replaceChildren(h("p", { class: "muted" }, "Loading students…"));
    try {
      const result = await api("/students?" + params.toString());
      students = result.items;
      total = result.total;
      paint();
    } catch (error) {
      list.replaceChildren(errBox(error));
    }
  }
  function paint() {
    heading.textContent = `Students (${total})`;
    list.replaceChildren(students.length ? table([
      { label: "Roll", render: (s) => s.roll_no ?? "–" },
      { label: "Name", render: (s) => s.name },
      { label: "Father name", render: (s) => s.father_name || "–" },
      { label: "Mother name", render: (s) => s.mother_name || "–" },
      { label: "Occupation", render: (s) => s.occupation || "–" },
      { label: "Admission no.", render: (s) => s.admission_no },
      { label: "Class", render: (s) => s.class_name },
      { label: "Date of birth", render: (s) => s.dob },
      { label: "", actions: true, render: (s) => [
        h("button", { class: "btn ghost small", onclick: () => modal("Edit student", fields, s, async (v) => { await api("/students/" + s.id, { method: "PUT", body: v }); toast("Saved"); viewStudents(box); }) }, "Edit"),
        h("button", { class: "btn danger small", onclick: () => confirmAdminPassword(
          `Remove ${s.name}?`,
          "Permanently remove this student and their attendance records.",
          async (v) => { await api("/students/" + s.id, { method: "DELETE", body: v }); toast("Student removed"); viewStudents(box); },
        ) }, "Remove")] },
    ], students) : empty("No students found", total ? "Try a different search or class." : "Click “Add student” to get started."));
    const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
    pager.replaceChildren(
      h("span", { class: "muted" }, `${total} students · Page ${page} of ${pageCount}`),
      h("div", { class: "pagination-actions" },
        h("button", {
          class: "btn ghost", disabled: page <= 1,
          onclick: () => { page -= 1; loadStudents(); },
        }, "Previous"),
        h("button", {
          class: "btn ghost", disabled: page >= pageCount,
          onclick: () => { page += 1; loadStudents(); },
        }, "Next")));
  }
  box.replaceChildren(heading,
    h("div", { class: "toolbar" }, field("Search", search), field("Class", cSel), h("button", { class: "btn", onclick: add }, "Add student")),
    list, pager);
  paint();
}

/* ---------- admin: teachers ---------- */
async function viewTeachers(box) {
  const [teachers, classes] = await Promise.all([api("/teachers"), api("/classes")]);
  const classOptions = classes.map((c) => [c.id, c.name]);
  const fields = (isNew) => [
    { name: "username", label: "Teacher ID", required: true, max: 30, hint: "Letters, numbers, dot, dash. The teacher signs in with this." },
    { name: "name", label: "Teacher name", required: true },
    { name: "phone", label: "Phone (optional)", type: "tel", max: 20 },
    { name: "password", label: isNew ? "Password" : "New password", type: "password", required: isNew, max: 100, hint: isNew ? "At least 6 characters. Share it with the teacher." : "Leave blank to keep the current password." },
    { name: "class_ids", label: "Assigned classes", type: "multiselect", options: classOptions, hint: "Teachers can access attendance for these classes." },
  ];
  box.replaceChildren(h("h2", {}, `Teachers (${teachers.length})`),
    h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: () => modal("Add teacher", fields(true), {}, async (v) => { await api("/teachers", { method: "POST", body: v }); toast("Teacher added"); viewTeachers(box); }) }, "Add teacher")),
    teachers.length ? table([
      { label: "Name", render: (t) => t.name }, { label: "Teacher ID", render: (t) => t.username }, { label: "Phone", render: (t) => t.phone || "–" },
      { label: "Assigned classes", render: (t) => t.classes.join(", ") || "None" },
      { label: "", actions: true, render: (t) => [
        h("button", { class: "btn ghost small", onclick: () => modal("Edit teacher", fields(false), t, async (v) => { await api("/teachers/" + t.id, { method: "PUT", body: v }); toast("Saved"); viewTeachers(box); }) }, "Edit"),
        h("button", { class: "btn danger small", onclick: () => confirmAdminPassword(
          `Remove ${t.name}?`,
          "Permanently remove this teacher and revoke their sign-in access.",
          async (v) => { await api("/teachers/" + t.id, { method: "DELETE", body: v }); toast("Teacher removed"); viewTeachers(box); },
        ) }, "Remove")] },
    ], teachers) : empty("No teachers yet", "Add a teacher and give them their ID and password."));
}

/* ---------- admin: classes ---------- */
async function viewClasses(box) {
  const classes = await api("/classes");
  const name = h("input", { type: "text", maxLength: 40, placeholder: "e.g. Hifz 1, Class 5-A", "aria-label": "New class name" });
  const addBtn = h("button", { class: "btn", onclick: async () => {
    try { await api("/classes", { method: "POST", body: { name: name.value } }); toast("Class added"); viewClasses(box); } catch (e) { toast(e.message, true); }
  } }, "Add class");
  box.replaceChildren(h("h2", {}, "Classes"), h("div", { class: "toolbar" }, field("New class", name), addBtn),
    classes.length ? table([
      { label: "Class", render: (c) => c.name }, { label: "Students", render: (c) => c.students },
      { label: "", actions: true, render: (c) => h("button", { class: "btn danger small", onclick: async () => {
        if (!confirm(`Remove class ${c.name}?`)) return;
        try { await api("/classes/" + c.id, { method: "DELETE" }); toast("Class removed"); viewClasses(box); } catch (e) { toast(e.message, true); }
      } }, "Remove") }], classes) : empty("No classes yet", "Type a class name above and click Add class."));
}

/* ---------- attendance (teacher + admin) ---------- */
async function viewAttendance(box) {
  const admin = state.user.role === "admin";
  const classes = await api("/classes");
  if (!classes.length) return box.replaceChildren(empty("No classes yet", admin ? "Add a class and students first." : "Ask the admin to add classes."));
  let classId = classes.some((c) => c.id === state.lastClass) ? state.lastClass : classes[0].id;
  let day = localISO();
  const cSel = select(classes.map((c) => [c.id, c.name]), classId, { "aria-label": "Class" });
  const dIn = h("input", { type: "date", max: day, value: day, "aria-label": "Date" });
  const body = h("div");
  cSel.onchange = () => { classId = +cSel.value; state.lastClass = classId; load(); };
  dIn.onchange = () => { if (dIn.value) { day = dIn.value; load(); } };
  box.replaceChildren(h("h2", {}, admin ? "Attendance" : "Take attendance"),
    h("div", { class: "toolbar" }, field("Class", cSel), field("Date", dIn)), body);
  load();

  async function load() {
    body.replaceChildren(h("p", { class: "muted" }, "Loading…"));
    let data;
    try { data = await api(`/attendance?class_id=${classId}&date=${day}`); } catch (e) { return body.replaceChildren(errBox(e)); }
    if (!data.students.length) return body.replaceChildren(empty("No students in this class", admin ? "Add students in the Students tab." : "Ask the admin to add students."));
    const readOnly = data.locked && !admin;
    const choices = admin ? [...ST, LEAVE] : (data.locked ? [...ST, LEAVE] : ST);
    const countChoices = data.locked || admin ? [...ST, LEAVE] : ST;
    const marks = {};
    data.students.forEach((s) => { marks[s.id] = s.status || "present"; });
    const counts = h("div", { class: "counts" });
    const rowBtns = {};
    const count = () => {
      const n = Object.fromEntries(countChoices.map(([k]) => [k, 0]));
      Object.values(marks).forEach((m) => { if (m in n) n[m]++; });
      counts.replaceChildren(...countChoices.map(([k, l]) => h("span", { class: "badge " + k }, `${l}: ${n[k]}`)), h("span", { class: "badge none" }, `Total: ${data.students.length}`));
    };
    const setMark = (id, k) => { marks[id] = k; rowBtns[id].forEach((b, i) => b.setAttribute("aria-pressed", String(choices[i][0] === k))); count(); };
    const rows = data.students.map((s, i) => {
      rowBtns[s.id] = choices.map(([k, l]) => h("button", { type: "button", class: "seg seg-" + k, "aria-pressed": String(marks[s.id] === k), disabled: readOnly, onclick: () => setMark(s.id, k) }, l));
      return h("div", { class: "roll-row" }, h("span", { class: "no" }, s.roll_no ?? i + 1), h("span", {}, s.name), h("div", { class: "segs" }, rowBtns[s.id]));
    });
    count();
    const save = h("button", { class: "btn", onclick: async () => {
      save.disabled = true;
      try {
        await api("/attendance", { method: "POST", body: { class_id: classId, date: day, records: Object.entries(marks).map(([id, status]) => ({ student_id: +id, status })) } });
        toast(admin && data.locked ? "Attendance updated" : "Attendance saved"); load();
      } catch (e) { toast(e.message, true); save.disabled = false; }
    } }, admin && data.locked ? "Update attendance" : "Save attendance");
    const allP = h("button", { class: "btn ghost", onclick: () => data.students.forEach((s) => setMark(s.id, "present")) }, "Mark all present");
    const lockToday = admin && day === localISO() && !data.locked
      ? ["absent", "leave"].map((status) => h("button", {
        class: status === "leave" ? "btn ghost leave-action" : "btn danger",
        onclick: async () => {
          const label = status === "leave" ? "leave" : "absent";
          if (!confirm(`Lock today's attendance as ${label}? All students will be marked ${label}. The admin can still update it later.`)) return;
          try {
            await api("/attendance/lock", { method: "POST", body: { class_id: classId, date: day, status } });
            toast(`Today's attendance locked; all students marked ${label}`);
            load();
          } catch (e) { toast(e.message, true); }
        },
      }, status === "leave" ? "Lock today as leave" : "Lock today (all absent)"))
      : [];
    body.replaceChildren(
      data.locked ? h("div", { class: "banner lock" }, readOnly
        ? (data.locked_reason === "day_closed"
          ? "This attendance day is closed and can no longer be changed by teachers."
          : `Manually locked by ${data.marked_by}. Ask the admin if something must change.`)
        : `Saved by ${data.marked_by}. As admin you can still edit it.`)
        : h("div", { class: "banner info" }, "Everyone starts as Present. Tap Absent or Late where needed, then save."),
      counts, h("div", { class: "roll" }, rows),
      readOnly ? null : h("div", { class: "savebar" }, allP, save, ...lockToday));
  }
}

/* ---------- messaging ---------- */
async function viewMessages(box) {
  const role = state.user.role;
  const admin = role === "admin";
  let firstPage = await api("/messages");
  let messages = firstPage.items.reverse();
  let hasMore = firstPage.has_more;
  const composer = h("div", { class: "message-compose-area" });
  const list = h("div", { class: "message-list" });
  const older = h("button", { class: "btn ghost", type: "button", hidden: !hasMore }, "Load older messages");
  const actions = h("div", { class: "toolbar" });
  if (admin) {
    actions.append(
      h("button", { class: "btn", type: "button", onclick: () => showComposer("student") }, "New announcement to all students"),
      h("button", { class: "btn ghost", type: "button", onclick: () => showComposer("teacher") }, "New announcement to all teachers"));
  } else if (role === "teacher") {
    actions.append(h("button", { class: "btn", type: "button", onclick: () => showComposer("student") }, "New announcement to all students"));
  }
  const content = [h("h2", {}, "Messages")];
  if (role === "student") {
    content.push(h("p", { class: "muted" }, "Announcements from the admin and teachers appear here."));
  }
  content.push(actions, composer, older, list);
  box.replaceChildren(...content);

  function showComposer(audience) {
    const audienceName = audience === "student" ? "all students" : "all teachers";
    const compose = h("textarea", {
      rows: 4, maxLength: 2000, required: true,
      placeholder: "Write an announcement (up to 2,000 characters)",
      "aria-label": "Announcement",
    });
    const send = h("button", { class: "btn", type: "submit" }, "Post announcement");
    const cancel = h("button", { class: "btn ghost", type: "button", onclick: () => composer.replaceChildren() }, "Cancel");
    const formError = h("p", { class: "form-error", role: "alert" });
    const form = h("form", { class: "message-compose" },
      h("strong", {}, `Announcement to ${audienceName}`),
      field("Message", compose), formError,
      h("div", { class: "toolbar" }, send, cancel));
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      formError.textContent = "";
      send.disabled = true;
      try {
        await api("/messages", { method: "POST", body: { audience, body: compose.value } });
        compose.value = "";
        toast("Announcement posted");
        await loadMessages(true);
      } catch (error) {
        formError.textContent = error.message;
      } finally {
        send.disabled = false;
      }
    });
    composer.replaceChildren(form);
    compose.focus();
  }

  function paint() {
    older.hidden = !hasMore;
    list.replaceChildren(...(messages.length ? messages.map((m) => {
      const card = h("article", { class: "message-card" },
        h("div", { class: "message-meta" },
          h("strong", {}, `${m.sender_name} → ${m.recipient_name}`),
          h("time", { dateTime: m.created_at }, new Date(m.created_at).toLocaleString())),
        h("p", { class: "message-body" }, m.body));
      if (state.user.role === "admin") {
        card.append(h("button", { class: "btn danger small", onclick: async () => {
          if (!confirm("Delete this message for everyone?")) return;
          try {
            await api("/messages/" + m.id, { method: "DELETE" });
            toast("Message deleted");
            await loadMessages(true);
          } catch (e) { toast(e.message, true); }
        } }, "Delete"));
      }
      return card;
    }) : [empty("No messages yet", "Announcements will appear here.")]));
  }

  async function loadMessages(reset = false) {
    const before = !reset && messages.length ? messages[0].id : null;
    const page = await api("/messages" + (before ? "?before=" + before : ""));
    const ordered = page.items.reverse();
    messages = reset ? ordered : ordered.concat(messages);
    hasMore = page.has_more;
    paint();
  }

  older.addEventListener("click", async () => {
    older.disabled = true;
    try { await loadMessages(); } catch (e) { toast(e.message, true); }
    finally { older.disabled = false; }
  });
  paint();
}

/* ---------- reports ---------- */
async function viewReports(box) {
  const classes = await api("/classes");
  if (!classes.length) return box.replaceChildren(empty("No classes yet", "Add classes and students to see reports."));
  const out = h("div");
  const cSel = select(classes.map((c) => [c.id, c.name]), classes[0].id, { "aria-label": "Class" });
  const sSel = h("select", { "aria-label": "Student" });
  async function loadStudents() {
    const list = await api("/students?class_id=" + cSel.value);
    sSel.replaceChildren(...list.map((s) => h("option", { value: s.id }, `${s.roll_no ? s.roll_no + ". " : ""}${s.name}`)));
    if (!list.length) return out.replaceChildren(empty("No students in this class", "Add students first."));
    studentReport(out, +sSel.value);
  }
  cSel.onchange = () => loadStudents().catch((e) => out.replaceChildren(errBox(e)));
  sSel.onchange = () => studentReport(out, +sSel.value);
  box.replaceChildren(h("h2", {}, "Student reports"), h("div", { class: "toolbar" }, field("Class", cSel), field("Student", sSel)), out);
  loadStudents().catch((e) => out.replaceChildren(errBox(e)));
}

async function viewStudent(box) {
  const u = state.user;
  const out = h("div");
  box.replaceChildren(h("h2", {}, `Assalamu alaikum, ${u.name}`), h("p", { class: "muted" }, `Class ${u.class_name} · Admission no. ${u.admission_no}`), verseStrip(), out);
  studentReport(out, null);
}

async function studentReport(out, sid) {
  const now = new Date();
  let year = now.getFullYear(), month = now.getMonth() + 1;
  const years = Array.from({ length: 6 }, (_, i) => [now.getFullYear() - i, now.getFullYear() - i]);
  const ySel = select(years, year, { "aria-label": "Year", onchange: () => { year = +ySel.value; load(); } });
  const mSel = select(MONTHS.map((m, i) => [i + 1, m]), month, { "aria-label": "Month", onchange: () => { month = +mSel.value; load(); } });
  const body = h("div");
  out.replaceChildren(h("div", { class: "toolbar" }, field("Month", mSel), field("Year", ySel)), body);
  load();

  async function load() {
    body.replaceChildren(h("p", { class: "muted" }, "Loading…"));
    let r;
    try { r = await api(`/report?year=${year}&month=${month}` + (sid ? `&student_id=${sid}` : "")); } catch (e) { return body.replaceChildren(errBox(e)); }
    const ms = r.month_summary, ys = r.year_summary;
    const pct = (s) => (s.percent == null ? "–" : s.percent + "%");
    body.replaceChildren(
      sid ? h("p", {}, h("strong", {}, r.student.name), ` · ${r.student.class_name} · ${r.student.admission_no}`) : null,
      h("h3", {}, `${MONTHS[month - 1]} ${year}`),
      h("div", { class: "tiles" }, tile(pct(ms), "Attendance", ms.percent != null && ms.percent < 75 ? "bad" : "ok"), tile(ms.present, "Present", "ok"), tile(ms.late, "Late", "warn"), tile(ms.absent, "Absent", "bad"), tile(ms.leave, "Leave")),
      r.days.length ? h("div", { class: "day-grid" }, r.days.map((d) => {
        const dt = new Date(d.date + "T00:00:00");
        return h("div", { class: "day " + d.status, title: d.status }, h("b", {}, dt.getDate()), WEEK[dt.getDay()], h("br"), d.status[0].toUpperCase() + d.status.slice(1));
      })) : empty("No attendance recorded", "Nothing has been marked for this month yet."),
      h("h3", { class: "yr" }, `Year ${year} summary`),
      h("div", { class: "tiles" }, tile(pct(ys), "Yearly attendance", ys.percent != null && ys.percent < 75 ? "bad" : "ok"), tile(ys.present, "Present", "ok"), tile(ys.late, "Late", "warn"), tile(ys.absent, "Absent", "bad"), tile(ys.leave, "Leave")),
      yearTable(r));
  }
  function yearTable(r) {
    const t = table([
      { label: "Month", render: (m) => MONTHS[m.month - 1] },
      { label: "Present", render: (m) => m.present }, { label: "Late", render: (m) => m.late }, { label: "Absent", render: (m) => m.absent }, { label: "Leave", render: (m) => m.leave },
      { label: "Attendance", render: (m) => {
        if (m.percent == null) return "–";
        const i = h("i", { class: m.percent < 75 ? "low" : "" });
        i.style.setProperty("--w", m.percent + "%");
        return h("span", {}, h("div", { class: "bar" }, i), `${m.percent}%`);
      } },
    ], r.yearly);
    return t;
  }
}

/* ---------- start ---------- */
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/sw.js").catch((error) => {
    console.error("Service worker registration failed.", error);
  });
}
(async function boot() {
  try {
    const [cfg, me] = await Promise.all([api("/config"), api("/me")]);
    state.name = cfg.name; document.title = cfg.name; state.user = me.user;
  } catch (e) {
    $app.replaceChildren(h("div", { class: "boot" }, h("p", {}, e.message), h("button", { class: "btn", onclick: () => location.reload() }, "Try again")));
    return;
  }
  render();
})();
