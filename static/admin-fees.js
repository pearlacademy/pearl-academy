// Pearl admin: fee plan, test sessions, packages, parent requests, online payments, admin alerts.
// Loaded by templates/index.html after its main script.

    // ---------- In-app dialogs (replace browser alert/confirm/prompt) ----------
    (function () {
      const queue = [];
      let busy = false;
      function el(tag, css, text) {
        const e = document.createElement(tag);
        if (css) e.style.cssText = css;
        if (text != null) e.textContent = text;
        return e;
      }
      function run() {
        if (busy || !queue.length) return;
        busy = true;
        const job = queue.shift();
        const prevFocus = document.activeElement;
        const overlay = el("div", "position:fixed;inset:0;z-index:100000;background:rgba(15,23,42,.55);display:flex;align-items:center;justify-content:center;padding:16px;backdrop-filter:blur(2px);");
        const card = el("div", "background:#fff;border-radius:18px;max-width:420px;width:100%;box-shadow:0 20px 60px rgba(0,0,0,.3);overflow:hidden;font-family:inherit;");
        card.setAttribute("role", "dialog");
        card.setAttribute("aria-modal", "true");
        const tone = { info: ["var(--pearl-primary, #2563eb)", "var(--pearl-accent-soft, #eff6ff)", "ℹ"], error: ["#e11d48", "#fff1f2", "!"], warn: ["#d97706", "#fffbeb", "?"], success: ["#059669", "#ecfdf5", "✓"] }[job.tone] || ["#2563eb", "#eff6ff", "ℹ"];
        const body = el("div", "padding:20px 20px 8px;display:flex;gap:12px;align-items:flex-start;");
        body.appendChild(el("div", `flex:none;width:36px;height:36px;border-radius:50%;background:${tone[1]};color:${tone[0]};display:flex;align-items:center;justify-content:center;font-weight:800;font-size:18px;`, tone[2]));
        const textWrap = el("div", "flex:1;min-width:0;");
        textWrap.appendChild(el("div", "font-weight:800;font-size:15px;color:#0f172a;margin-bottom:4px;", job.title));
        textWrap.appendChild(el("div", "font-size:13px;color:#475569;white-space:pre-wrap;word-break:break-word;line-height:1.45;", job.message));
        let input = null;
        if (job.kind === "prompt") {
          input = el("input", "margin-top:12px;width:100%;border:1px solid #cbd5e1;border-radius:10px;padding:8px 10px;font-size:13px;outline:none;");
          input.type = "text";
          input.value = job.defaultValue || "";
          textWrap.appendChild(input);
        }
        body.appendChild(textWrap);
        const actions = el("div", "padding:14px 20px 18px;display:flex;justify-content:flex-end;gap:8px;");
        function close(result) {
          overlay.remove();
          document.removeEventListener("keydown", onKey, true);
          busy = false;
          try { prevFocus && prevFocus.focus && prevFocus.focus(); } catch (e) {}
          job.resolve(result);
          run();
        }
        const okValue = () => (job.kind === "prompt" ? input.value : true);
        const cancelValue = job.kind === "prompt" ? null : false;
        if (job.kind !== "alert") {
          const cancel = el("button", "padding:8px 16px;border-radius:10px;border:1px solid #cbd5e1;background:#fff;color:#334155;font-weight:700;font-size:13px;cursor:pointer;", job.cancelText || "Cancel");
          cancel.type = "button";
          cancel.onclick = () => close(cancelValue);
          actions.appendChild(cancel);
        }
        const ok = el("button", `padding:8px 18px;border-radius:10px;border:0;background:${job.danger ? "#e11d48" : "var(--pearl-primary, #2563eb)"};color:#fff;font-weight:700;font-size:13px;cursor:pointer;`, job.okText || "OK");
        ok.type = "button";
        ok.onclick = () => close(okValue());
        actions.appendChild(ok);
        function onKey(ev) {
          if (ev.key === "Escape") { ev.stopPropagation(); close(job.kind === "alert" ? undefined : cancelValue); }
          else if (ev.key === "Enter" && (job.kind !== "prompt" || ev.target === input)) { ev.preventDefault(); ev.stopPropagation(); close(job.kind === "alert" ? undefined : okValue()); }
        }
        document.addEventListener("keydown", onKey, true);
        overlay.addEventListener("mousedown", (ev) => { if (ev.target === overlay && job.kind === "alert") close(undefined); });
        card.appendChild(body);
        card.appendChild(actions);
        overlay.appendChild(card);
        document.body.appendChild(overlay);
        (input || ok).focus();
        if (input) input.select();
      }
      function enqueue(job) { return new Promise((resolve) => { job.resolve = resolve; queue.push(job); run(); }); }
      function guessTone(msg) {
        const m = String(msg).toLowerCase();
        if (/fail|error|could not|cannot|invalid|not found|denied|unable|required|please/.test(m)) return "error";
        if (/success|saved|updated|sent|deleted|created|copied/.test(m)) return "success";
        return "info";
      }
      window.appAlert = (message, title) => enqueue({ kind: "alert", message: String(message ?? ""), title: title || "Notice", tone: guessTone(message) });
      window.appConfirm = (message, opts = {}) => enqueue({ kind: "confirm", message: String(message ?? ""), title: opts.title || "Please confirm", tone: "warn", danger: opts.danger !== false && /delete|remove|permanent/i.test(message), okText: opts.okText || "Yes, continue", cancelText: opts.cancelText });
      window.appPrompt = (message, defaultValue = "", opts = {}) => enqueue({ kind: "prompt", message: String(message ?? ""), defaultValue, title: opts.title || "Enter a value", tone: "info", okText: opts.okText || "OK" });
      window.appForm = (title, fields, opts = {}) => new Promise((resolve) => {
        const prevFocus = document.activeElement;
        const overlay = el("div", "position:fixed;inset:0;z-index:100000;background:rgba(15,23,42,.55);display:flex;align-items:center;justify-content:center;padding:16px;backdrop-filter:blur(2px);");
        const card = el("form", "background:var(--pearl-surface, #fff);border-radius:18px;max-width:440px;accent-color:var(--pearl-primary, #2563eb);width:100%;max-height:90vh;overflow:auto;box-shadow:0 20px 60px rgba(0,0,0,.3);padding:20px;");
        card.appendChild(el("div", "font-weight:800;font-size:15px;color:var(--pearl-text, #0f172a);margin-bottom:12px;", title));
        const getters = {};
        const inputCss = "width:100%;border:1px solid #cbd5e1;border-radius:10px;padding:8px 10px;font-size:13px;outline:none;background:#fff;";
        fields.forEach((f) => {
          const wrap = el("div", "margin-bottom:10px;");
          if (f.type !== "checkbox") wrap.appendChild(el("label", "display:block;font-size:11px;font-weight:700;color:#475569;margin-bottom:3px;", f.label));
          if (f.type === "select") {
            const sel = el("select", inputCss);
            (f.options || []).forEach((o) => { const op = el("option", "", o.label); op.value = o.value; if (String(o.value) === String(f.value)) op.selected = true; sel.appendChild(op); });
            wrap.appendChild(sel); getters[f.key] = () => sel.value;
          } else if (f.type === "checkbox") {
            const row = el("label", "display:flex;gap:8px;align-items:flex-start;font-size:12px;color:#334155;cursor:pointer;");
            const cb = el("input"); cb.type = "checkbox"; cb.checked = !!f.value; row.appendChild(cb);
            row.appendChild(el("span", "", f.label)); wrap.appendChild(row); getters[f.key] = () => cb.checked;
          } else if (f.type === "checks") {
            const grid = el("div", "display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px;max-height:160px;overflow:auto;border:1px solid #e2e8f0;border-radius:10px;padding:8px;");
            const boxes = [];
            (f.options || []).forEach((o) => {
              const row = el("label", "display:flex;gap:6px;align-items:center;font-size:12px;color:#334155;cursor:pointer;");
              const cb = el("input"); cb.type = "checkbox"; cb.value = o.value; cb.checked = (f.value || []).includes(o.value);
              row.appendChild(cb); row.appendChild(el("span", "", o.label)); grid.appendChild(row); boxes.push(cb);
            });
            wrap.appendChild(grid); getters[f.key] = () => boxes.filter((b) => b.checked).map((b) => b.value);
          } else {
            const inp = el("input", inputCss); inp.type = f.type || "text"; inp.value = f.value ?? "";
            if (f.placeholder) inp.placeholder = f.placeholder;
            if (f.min != null) inp.min = f.min;
            wrap.appendChild(inp); getters[f.key] = () => inp.value;
          }
          if (f.hint) wrap.appendChild(el("div", "font-size:10px;color:#64748b;margin-top:2px;", f.hint));
          card.appendChild(wrap);
        });
        const errBox = el("div", "color:#e11d48;font-size:12px;font-weight:600;min-height:16px;margin-bottom:6px;");
        card.appendChild(errBox);
        const actions = el("div", "display:flex;justify-content:flex-end;gap:8px;");
        const cancel = el("button", "padding:8px 16px;border-radius:10px;border:1px solid #cbd5e1;background:#fff;color:#334155;font-weight:700;font-size:13px;cursor:pointer;", "Cancel");
        cancel.type = "button";
        const ok = el("button", "padding:8px 18px;border-radius:10px;border:0;background:var(--pearl-primary, #2563eb);color:#fff;font-weight:700;font-size:13px;cursor:pointer;", opts.okText || "Save");
        ok.type = "submit";
        actions.appendChild(cancel); actions.appendChild(ok); card.appendChild(actions);
        function close(v) { overlay.remove(); document.removeEventListener("keydown", onKey, true); try { prevFocus && prevFocus.focus && prevFocus.focus(); } catch (e) {} resolve(v); }
        function onKey(ev) { if (ev.key === "Escape") { ev.stopPropagation(); close(null); } }
        document.addEventListener("keydown", onKey, true);
        cancel.onclick = () => close(null);
        card.addEventListener("submit", (ev) => {
          ev.preventDefault();
          const out = {};
          for (const f of fields) {
            out[f.key] = getters[f.key]();
            if (f.required && (out[f.key] === "" || (Array.isArray(out[f.key]) && !out[f.key].length))) { errBox.textContent = `${f.label} is required.`; return; }
          }
          close(out);
        });
        overlay.appendChild(card); document.body.appendChild(overlay);
        const first = card.querySelector("input,select"); if (first) first.focus();
      });
      window.alert = (message) => { appAlert(message); };
    })();

    const parentRequestTypes = {
      SUBJECTS: "Change subjects",
      TEST_WITH_TUITION: "Tests with tuition",
      TEST_ONLY: "Tests only",
    };

    function showParentEnrollmentOptions(form, data) {
      form.elements.subject_changes.checked = data.options.subject_changes;
      form.elements.test_applications.checked = data.options.test_applications;
      form.elements.show_packages.checked = data.options.show_packages;
      renderParentRequests([...data.requests, ...(window.__parentRequests || []).filter(r => r.kind === "TEST_FEE_CHANGE")]);
    }

    async function loadParentEnrollmentOptions() {
      const form = document.getElementById("parent-enrollment-options");
      const status = form.querySelector("[role=status]");
      form.querySelector("button").disabled = true;
      status.textContent = "";
      try {
        const res = await fetch("/api/fee-plan/parent-options", { cache: "no-store" });
        if (!res.ok) throw new Error("Could not load parent options.");
        showParentEnrollmentOptions(form, await res.json());
        form.querySelector("button").disabled = false;
      } catch (error) {
        status.textContent = error.message;
      }
    }

    async function saveParentEnrollmentOptions(event) {
      event.preventDefault();
      const form = event.currentTarget;
      const status = form.querySelector("[role=status]");
      const submit = form.querySelector("button");
      submit.disabled = true;
      try {
        const res = await fetch("/api/fee-plan/parent-options", {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ subject_changes: form.elements.subject_changes.checked,
            test_applications: form.elements.test_applications.checked,
            show_packages: form.elements.show_packages.checked }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not save parent options.");
        showParentEnrollmentOptions(form, data);
        status.textContent = "Parent options saved.";
      } catch (error) {
        status.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
    }

    // ---------- Fee plan settings editor ----------
    let feePlanState = null;
    let feePlanView = "tuition";
    let feePlanClass = "Class 9";
    let feePlanTestClass = "";   // "" = prices for every class; otherwise one class's own test prices
    const FP_CAP_COUNTS = ["7", "8"];
    const FP_CLASS_ORDER = ["Class 9", "Class 10", "1st Year", "2nd Year"];
    const FP_PACKAGES = { "7": "Optional cap: 7 subjects (when Tarjuma is not one of them)", "8": "Optional cap: all 8 subjects" };

    const FP_QURAN = /quran|nazra|hifz|tafseer|tarjuma|tajweed/i;
    async function loadFeePlanEditor() {
      const box = document.getElementById("fee-plan-editor");
      if (!box) return;
      if (window.location.protocol === "file:") {
        box.textContent = "Open the Pearl dashboard through the running app to load and edit fee settings.";
        return;
      }
      try {
        const res = await fetch("/api/fee-plan/settings", { cache: "no-store" });
        if (!res.ok) throw new Error("Could not load the fee plan.");
        const data = await res.json();
        const selected = data.scheduled_plans?.find(version => version.effective_from === data.next_month)?.plan || data.plan;
        feePlanState = {
          allClasses: (data.classes || []).filter(name => !FP_QURAN.test(name)),
          effective_from: data.next_month,
          next_month: data.next_month,
          today: data.today,
          choice_groups: (selected.choice_groups || []).map(group => group.join(", ")).join("\n"),
          classes: Array.from(new Set([...FP_CLASS_ORDER, ...Object.keys(selected.classes)]))
            .filter(name => Object.hasOwn(selected.classes, name)).map(name => [name, selected.classes[name]])
            .map(([name, cfg]) => ({
            name, religion: cfg.religion || "",
            rows: Object.entries(cfg.rates || {}).map(([subject, rate]) => ({ subject, rate })),
            caps: Object.assign({}, cfg.caps || {})
          })),
          prices: (data.test_prices || []).map(p => ({
            effective_from: p.effective_from,
            editable: p.effective_from > data.today,
            // groups[""] = prices for every class; groups["Class 9"] etc. = that class's own prices
            groups: Object.assign({ "": fpTestGroup(p.member, p.walkin) },
              Object.fromEntries(Object.entries(p.classes || {}).map(([cls, blocks]) => [cls, fpTestGroup(blocks.member, blocks.walkin)])))
          }))
        };
        renderFeePlanEditor();
      } catch (e) {
        box.innerHTML = `<p class="text-xs text-rose-600">${escapeHtml(e.message || "Could not load.")}</p>`;
      }
    }

    function fpTestGroup(member, walkin) {
      return {
        member_cap: member?.cap || "", walkin_cap: walkin?.cap || "",
        rows: Array.from(new Set([...Object.keys(member?.rates || {}), ...Object.keys(walkin?.rates || {})]))
          .map(subject => ({ subject, member: (member?.rates || {})[subject] ?? "", walkin: (walkin?.rates || {})[subject] ?? "" }))
      };
    }

    function fpCopyTestGroup(group) {
      return { member_cap: group.member_cap, walkin_cap: group.walkin_cap, rows: group.rows.map(row => ({ ...row })) };
    }

    function addFutureTestPrices() {
      const st = feePlanState;
      const latest = st.prices.at(-1) || { groups: { "": { rows: [], member_cap: "", walkin_cap: "" } } };
      const start = new Date(Math.max(Date.parse(st.today), Date.parse(latest.effective_from) || 0));
      start.setUTCDate(start.getUTCDate() + 1);
      st.prices.push({
        editable: true, effective_from: start.toISOString().slice(0, 10),
        groups: Object.fromEntries(Object.entries(latest.groups).map(([cls, group]) => [cls, fpCopyTestGroup(group)]))
      });
    }

    function renderFeePlanEditor() {
      const box = document.getElementById("fee-plan-editor");
      const st = feePlanState;
      const inp = "min-w-0 border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-indigo-400";
      const pill = selected => "px-4 py-2.5 rounded-lg border text-sm font-semibold " +
        (selected ? "bg-indigo-700 text-white border-indigo-700" : "bg-white text-slate-700 border-slate-300 hover:border-indigo-500");
      const selectedClass = st.classes.find(c => c.name === feePlanClass) || st.classes[0];
      const classHtml = st.classes.map((c, ci) => {
        if (c !== selectedClass) return "";
        const configured = c.rows.some(r => Number(r.rate) > 0);
        return `<section class="border border-slate-200 rounded-xl p-4 space-y-4">
          <div>
            <h4 class="text-base font-bold text-slate-900">${escapeHtml(c.name)} monthly tuition</h4>
            <p class="mt-1 text-sm text-slate-600">${configured ? "Six subjects or fewer are charged at the sum of their subject prices." : "No tuition prices set. Add subjects and enter their monthly prices to enable subject pricing for this class."}</p>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            ${FP_CAP_COUNTS.map(k => `<label class="block rounded-xl border border-indigo-100 bg-indigo-50 p-3 text-sm font-semibold">
              ${FP_PACKAGES[k]}
              <span class="mt-2 flex items-center gap-2"><span>Rs.</span><input class="${inp} w-full" type="number" min="0"
                data-fp="cap" data-ci="${ci}" data-key="${k}" value="${escapeHtml(c.caps[k] ?? "")}" placeholder="No cap"></span>
            </label>`).join("")}
          </div>
          <div class="space-y-2">
            <h5 class="text-sm font-bold">Individual subject prices</h5>
            <div class="grid grid-cols-[1fr_90px_28px] gap-1.5 items-center text-[10px] font-bold text-slate-500 uppercase"><span>Subject</span><span>Monthly Rs.</span><span></span></div>
            ${c.rows.map((r, ri) => `<div class="grid grid-cols-[1fr_90px_28px] gap-1.5 items-center">
              <input class="${inp}" data-fp="subject" data-ci="${ci}" data-ri="${ri}" value="${escapeHtml(r.subject)}">
              <input class="${inp}" type="number" min="0" aria-label="Monthly price for ${escapeHtml(r.subject || "new subject")}" data-fp="rate" data-ci="${ci}" data-ri="${ri}" value="${escapeHtml(r.rate)}">
              <button type="button" data-fp-act="del-subject" data-ci="${ci}" data-ri="${ri}" class="text-rose-500 hover:text-rose-700" aria-label="Remove subject" title="Remove subject"><i class="fa-solid fa-trash text-xs"></i></button>
            </div>`).join("")}
            <button type="button" data-fp-act="add-subject" data-ci="${ci}" class="text-[11px] font-bold text-indigo-700 hover:underline">+ Add subject</button>
          </div>
          <details class="border-t border-slate-200 pt-3">
            <summary class="cursor-pointer text-sm font-semibold">Class subject rule</summary>
            <label class="mt-3 block text-sm">Islamiat or Pak Studies for this class
              <input class="${inp} mt-1 block w-full sm:w-auto" data-fp="religion" data-ci="${ci}" value="${escapeHtml(c.religion)}">
            </label>
          </details>
        </section>`;
      }).join("");
      const todayIndex = st.prices.findLastIndex(p => p.effective_from && p.effective_from <= st.today);
      if (feePlanView === "tests" && !st.prices.some(p => p.editable)) addFutureTestPrices();
      const testClassNames = st.classes.map(c => c.name);
      if (!["", ...testClassNames].includes(feePlanTestClass)) feePlanTestClass = "";
      const testClassLabel = feePlanTestClass || "All classes";
      const priceHtml = st.prices.map((p, pi) => {
        const locked = !p.editable;
        const heading = pi === todayIndex ? "Prices in effect today" : locked ? "Past prices" : "Edit test prices";
        const group = p.groups[feePlanTestClass];
        const usesDefault = feePlanTestClass !== "" && !group;
        if (locked) return `<details class="rounded-xl border border-slate-200 p-4">
          <summary class="cursor-pointer text-sm font-semibold">${heading} · ${escapeHtml(p.effective_from)} · ${escapeHtml(testClassLabel)}</summary>
          ${usesDefault ? `<p class="mt-3 text-sm text-slate-600">${escapeHtml(feePlanTestClass)} has no separate test prices, so it uses the prices for all classes.</p>` : `
          <table class="mt-3 w-full text-left text-sm">
            <thead><tr><th>Subject</th><th>Tuition student</th><th>Test-only student</th></tr></thead>
            <tbody>${group.rows.map(r => `<tr class="border-t border-slate-100"><td class="py-2">${escapeHtml(r.subject)}</td>
              <td>${r.member === "" ? "—" : "Rs. " + escapeHtml(r.member)}</td><td>${r.walkin === "" ? "—" : "Rs. " + escapeHtml(r.walkin)}</td></tr>`).join("")}</tbody>
          </table>`}
        </details>`;
        return `<details class="border border-slate-200 rounded-xl p-4" open>
          <summary class="cursor-pointer text-sm font-bold">${heading}${p.effective_from ? " · " + escapeHtml(p.effective_from) : ""}</summary>
          <fieldset class="mt-3 space-y-2">
          <div class="flex flex-wrap items-end gap-3">
            <label class="text-[11px] text-slate-600">Starts on<br><input type="date" class="${inp}" data-fp="p-date" data-pi="${pi}" value="${escapeHtml(p.effective_from)}"></label>
            ${group ? `<label class="text-[11px] text-slate-600">Max per tuition student (Rs.)<br><input type="number" min="0" class="${inp} w-24" data-fp="p-mcap" data-pi="${pi}" value="${escapeHtml(group.member_cap)}"></label>
            <label class="text-[11px] text-slate-600">Max per test-only student (Rs.)<br><input type="number" min="0" class="${inp} w-24" data-fp="p-wcap" data-pi="${pi}" value="${escapeHtml(group.walkin_cap)}"></label>` : ""}
            ${st.prices.filter(price => price.editable).length > 1 ? `<button type="button" data-fp-act="del-price" data-pi="${pi}" class="text-xs font-bold text-rose-600 hover:underline ml-auto">Remove list</button>` : ""}
          </div>
          ${usesDefault ? `<div class="rounded-xl border border-indigo-100 bg-indigo-50 p-3 text-sm">
            <p>${escapeHtml(feePlanTestClass)} has no separate test prices, so it uses the prices for all classes.</p>
            <button type="button" data-fp-act="start-class-prices" data-pi="${pi}" class="mt-2 ${pill(true)}">Set separate prices for ${escapeHtml(feePlanTestClass)}</button>
          </div>` : `
          <div class="grid grid-cols-[1fr_80px_80px_28px] gap-1.5 text-[10px] font-bold text-slate-500 uppercase"><span>Subject</span><span>Tuition</span><span>Test-only</span><span></span></div>
          ${group.rows.map((r, ri) => `<div class="grid grid-cols-[1fr_80px_80px_28px] gap-1.5 items-center">
            <input class="${inp}" data-fp="p-subject" data-pi="${pi}" data-ri="${ri}" value="${escapeHtml(r.subject)}">
            <input class="${inp}" type="number" min="0" aria-label="Tuition student price for ${escapeHtml(r.subject || "new subject")}" data-fp="p-member" data-pi="${pi}" data-ri="${ri}" value="${escapeHtml(r.member)}">
            <input class="${inp}" type="number" min="0" aria-label="Test-only price for ${escapeHtml(r.subject || "new subject")}" data-fp="p-walkin" data-pi="${pi}" data-ri="${ri}" value="${escapeHtml(r.walkin)}">
            <button type="button" data-fp-act="del-price-row" data-pi="${pi}" data-ri="${ri}" class="text-rose-500 hover:text-rose-700"><i class="fa-solid fa-trash text-xs"></i></button>
          </div>`).join("")}
          <div class="flex flex-wrap gap-4">
            <button type="button" data-fp-act="add-price-row" data-pi="${pi}" class="text-[11px] font-bold text-indigo-700 hover:underline">+ Add subject</button>
            ${feePlanTestClass !== "" ? `<button type="button" data-fp-act="drop-class-prices" data-pi="${pi}" class="text-[11px] font-bold text-rose-600 hover:underline">Use the prices for all classes instead</button>` : ""}
          </div>`}
          </fieldset>
        </details>`;
      }).reverse().join("");
      box.innerHTML = `
        <div class="flex flex-wrap gap-2" role="group" aria-label="Fee type">
          <button type="button" class="${pill(feePlanView === "tuition")}" aria-pressed="${feePlanView === "tuition"}" data-fp-act="tuition">Monthly tuition</button>
          <button type="button" class="${pill(feePlanView === "tests")}" aria-pressed="${feePlanView === "tests"}" data-fp-act="tests">Test prices</button>
        </div>
        ${feePlanView === "tuition" ? `
          <details class="rounded-xl border border-slate-200 p-3" ${st.classes.length ? "" : "open"}>
            <summary class="cursor-pointer text-sm font-semibold">Which classes use the fee plan?</summary>
            <p class="mt-2 text-xs text-slate-500">Subject prices, tests and packages are offered only for the classes you tick. Quran classes are not included. Un-ticking a class never changes old invoices.</p>
            <div class="mt-2 flex flex-wrap gap-2">${(st.allClasses || []).map(name => { const on = st.classes.some(c => c.name === name);
              return `<button type="button" class="${pill(on)} !px-3 !py-1.5 !text-xs" aria-pressed="${on}" data-fp-act="toggle-class" data-cls="${escapeHtml(name)}">${on ? "&check; " : ""}${escapeHtml(name)}</button>`; }).join("")}</div>
          </details>
          <div class="flex flex-wrap gap-2" role="group" aria-label="Class">
            ${st.classes.map((c, ci) => `<button type="button" class="${pill(c === selectedClass)}" aria-pressed="${c === selectedClass}" data-fp-act="class" data-ci="${ci}">${escapeHtml(c.name)}</button>`).join("")}
          </div>
          ${classHtml}
          <label class="block text-sm font-semibold">Start month for new enrollments
            <input type="month" class="${inp} mt-1 block" data-fp="effective" min="${escapeHtml(st.next_month)}" value="${escapeHtml(st.effective_from)}">
          </label>
          <details class="rounded-xl border border-slate-200 p-3">
            <summary class="cursor-pointer text-sm font-semibold">Subjects students choose between</summary>
            <label class="mt-2 block text-sm">Enter one group per line, such as Computer, Biology
              <textarea class="${inp} mt-1 block w-full" data-fp="choices">${escapeHtml(st.choice_groups)}</textarea>
            </label>
          </details>` : `
          <div>
            <h4 class="text-base font-bold">Prices per test session</h4>
            <p class="mt-1 text-sm text-slate-600">Pick a class to give it its own test prices. A class with no prices of its own uses the prices for all classes. Choose the first test date the new prices should apply to.</p>
          </div>
          <div class="flex flex-wrap gap-2" role="group" aria-label="Class">
            ${["", ...testClassNames].map(name => `<button type="button" class="${pill(name === feePlanTestClass)}" aria-pressed="${name === feePlanTestClass}" data-fp-act="test-class" data-cls="${escapeHtml(name)}">${name === "" ? "All classes" : escapeHtml(name)}</button>`).join("")}
          </div>
          <div class="space-y-3">${priceHtml}</div>
          <button type="button" data-fp-act="add-price" class="${pill(false)}">+ Schedule another price change</button>`}
        <button type="button" data-fp-act="save" class="${pill(true)}">${feePlanView === "tuition" ? "Save monthly tuition" : "Save test prices"}</button>`;
    }

    document.addEventListener("input", (ev) => {
      const t = ev.target; const k = t?.dataset?.fp;
      if (!k || !feePlanState) return;
      const ci = Number(t.dataset.ci), ri = Number(t.dataset.ri), pi = Number(t.dataset.pi);
      if (k === "effective") feePlanState.effective_from = t.value;
      else if (k === "choices") feePlanState.choice_groups = t.value;
      else if (k === "religion") feePlanState.classes[ci].religion = t.value;
      else if (k === "subject") feePlanState.classes[ci].rows[ri].subject = t.value;
      else if (k === "rate") feePlanState.classes[ci].rows[ri].rate = t.value;
      else if (k === "cap") feePlanState.classes[ci].caps[t.dataset.key] = t.value;
      else if (k === "p-date") feePlanState.prices[pi].effective_from = t.value;
      else if (k === "p-mcap") feePlanState.prices[pi].groups[feePlanTestClass].member_cap = t.value;
      else if (k === "p-wcap") feePlanState.prices[pi].groups[feePlanTestClass].walkin_cap = t.value;
      else if (k === "p-subject") feePlanState.prices[pi].groups[feePlanTestClass].rows[ri].subject = t.value;
      else if (k === "p-member") feePlanState.prices[pi].groups[feePlanTestClass].rows[ri].member = t.value;
      else if (k === "p-walkin") feePlanState.prices[pi].groups[feePlanTestClass].rows[ri].walkin = t.value;
    });

    document.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-fp-act]");
      if (!b || !feePlanState) return;
      const act = b.dataset.fpAct, ci = Number(b.dataset.ci), ri = Number(b.dataset.ri), pi = Number(b.dataset.pi);
      if (act === "tuition" || act === "tests") feePlanView = act;
      else if (act === "class") feePlanClass = feePlanState.classes[ci].name;
      else if (act === "toggle-class") {
        const name = b.dataset.cls, at = feePlanState.classes.findIndex(c => c.name === name);
        if (at >= 0) feePlanState.classes.splice(at, 1);
        else {
          const religion = /^(class 10|10|2nd)/i.test(name) ? "Pak Studies" : (/^(class 9|9|1st)/i.test(name) ? "Islamiat" : "");
          feePlanState.classes.push({ name, religion, rows: [], caps: {} });
          feePlanClass = name;
        }
      }
      else if (act === "add-subject") feePlanState.classes[ci].rows.push({ subject: "", rate: "" });
      else if (act === "del-subject") feePlanState.classes[ci].rows.splice(ri, 1);
      else if (act === "test-class") feePlanTestClass = b.dataset.cls || "";
      else if (act === "start-class-prices") {
        // Start from the prices for all classes so the admin only changes what differs.
        feePlanState.prices[pi].groups[feePlanTestClass] = fpCopyTestGroup(feePlanState.prices[pi].groups[""]);
      }
      else if (act === "drop-class-prices") delete feePlanState.prices[pi].groups[feePlanTestClass];
      else if (act === "add-price-row") feePlanState.prices[pi].groups[feePlanTestClass].rows.push({ subject: "", member: "", walkin: "" });
      else if (act === "del-price-row") feePlanState.prices[pi].groups[feePlanTestClass].rows.splice(ri, 1);
      else if (act === "del-price") feePlanState.prices.splice(pi, 1);
      else if (act === "add-price") addFutureTestPrices();
      else if (act === "save") { saveFeePlan(); return; }
      renderFeePlanEditor();
    });

    async function saveFeePlan() {
      const st = feePlanState;
      const plan = { choice_groups: st.choice_groups.split("\n").map(group => group.split(",").map(s => s.trim()).filter(Boolean)), classes: {} };
      st.classes.forEach(c => {
        const rates = {};
        c.rows.forEach(r => { if (r.subject.trim() && r.rate !== "") rates[r.subject.trim()] = Number(r.rate); });
        plan.classes[c.name] = { religion: c.religion, rates, caps: c.caps };
      });
      const packTestGroup = group => {
        const member = {}, walkin = {};
        group.rows.forEach(r => {
          if (!r.subject.trim()) return;
          if (r.member !== "") member[r.subject.trim()] = Number(r.member);
          if (r.walkin !== "") walkin[r.subject.trim()] = Number(r.walkin);
        });
        return { member: { cap: Number(group.member_cap) || 0, rates: member }, walkin: { cap: Number(group.walkin_cap) || 0, rates: walkin } };
      };
      const test_prices = st.prices.map(p => {
        const base = packTestGroup(p.groups[""]);
        const classes = {};
        Object.entries(p.groups).forEach(([cls, group]) => { if (cls !== "") classes[cls] = packTestGroup(group); });
        return { effective_from: p.effective_from, ...base, ...(Object.keys(classes).length ? { classes } : {}) };
      });
      try {
        const savingTuition = feePlanView === "tuition";
        const payload = savingTuition ? { plan, effective_from: st.effective_from } : { test_prices };
        const res = await fetch("/api/fee-plan/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not save.");
        await alert(savingTuition ? `Monthly tuition saved from ${st.effective_from}.` : "Test prices saved.");
      } catch (e) { alert(e.message || "Could not save the fee plan."); }
    }

    // ---------- Per-student fee plan (edit student modal) ----------
    let efpState = null;

    async function loadStudentFeePlan(studentId) {
      efpState = null;
      const box = document.getElementById("efp-subjects");
      box.textContent = "Loading…";
      efpState = null;
      try {
        const res = await fetch(`/api/fee-plan/student/${encodeURIComponent(studentId)}`, { cache: "no-store" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not load test subjects.");
        efpState = { studentId, offered: data.offered, groups: data.choice_groups, subjects: new Set(data.test_subjects) };
        efpRender();
      } catch (e) {
        box.textContent = e.message || "Could not load test subjects.";
      }
    }

    function efpRender() {
      const box = document.getElementById("efp-subjects");
      box.innerHTML = efpState.offered.map(s => `<label class="flex items-center gap-1.5 text-xs"><input type="checkbox" data-efp-subject="${escapeHtml(s)}" ${efpState.subjects.has(s) ? "checked" : ""}> ${escapeHtml(s)}</label>`).join("");
    }

    document.addEventListener("change", (ev) => {
      const name = ev.target.dataset?.efpSubject;
      if (!efpState || !name) return;
      if (ev.target.checked) {
        efpState.groups.filter(group => group.includes(name)).flat().forEach(subject => efpState.subjects.delete(subject));
        efpState.subjects.add(name);
      } else {
        efpState.subjects.delete(name);
      }
      efpRender();
    });

    async function applyStudentFeePlan() {
      if (!efpState) return;
      try {
        const res = await fetch(`/api/fee-plan/student/${encodeURIComponent(efpState.studentId)}`, {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ test_subjects: Array.from(efpState.subjects) })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not save test subjects.");
        await alert("Test subject preferences saved.");
      } catch (e) {
        alert(e.message);
      }
    }

    // ---------- Test sessions & test fees ----------
    const TF_STATUS_STYLE = { PENDING: "bg-amber-50 text-amber-800", PAID: "bg-emerald-50 text-emerald-700", WAIVED: "bg-slate-100 text-slate-500" };

    function tfMonthLabel(key) {
      const [y, m] = key.split("-").map(Number);
      return new Date(y, m - 1, 1).toLocaleString(undefined, { month: "long", year: "numeric" });
    }
    function tfThisAndNext() {
      const now = new Date();
      const cur = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
      const n = new Date(now.getFullYear(), now.getMonth() + 1, 1);
      return [cur, `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}`];
    }

    async function loadTestReminderPreview() {
      const list = document.getElementById("test-reminder-preview");
      try {
        const response = await fetch("/api/test-fees/reminder-preview", { cache: "no-store" });
        if (!response.ok) throw new Error("Could not load reminder preview.");
        const rows = await response.json();
        list.innerHTML = rows.map(row => `<li>${escapeHtml(row.student_name)} · ${escapeHtml(row.title)} · Rs. ${Number(row.amount)} · due ${escapeHtml(row.due_date)}</li>`).join("")
          || "<li>No test fees due.</li>";
      } catch (error) {
        list.textContent = error.message;
      }
    }

    async function loadCombinedPayments() {
      const list = document.getElementById("combined-payments-list");
      try {
        const res = await fetch("/api/fees/combined-payments", { cache: "no-store" });
        if (!res.ok) throw new Error("Could not load online payments.");
        const rows = await res.json();
        list.innerHTML = rows.length ? rows.map(row => `<article class="rounded-lg border border-slate-200 p-3">
          <p class="flex justify-between gap-2 text-sm font-bold"><span>${escapeHtml(row.family_name)}</span><span>Rs. ${Number(row.total).toLocaleString("en-PK")}</span></p>
          <p class="text-xs">${row.tuition ? "Tuition Rs. " + Number(row.tuition) + " + " : ""}Test fees Rs. ${Number(row.test_fees)}</p>
          <p class="mt-1 text-xs">${escapeHtml(row.payment_method)} · Transaction ID ${escapeHtml(row.transaction_ref)}</p>
          ${row.status === "APPROVED" ? '<p class="mt-2 text-xs font-bold text-emerald-700">Approved · Fees marked paid</p>' : `<div class="mt-2 flex gap-2">
            <button type="button" class="rounded bg-indigo-700 px-3 py-2 text-xs font-bold text-white" data-combined-id="${escapeHtml(row.id)}" data-combined-action="approve">Approve payment</button>
            <button type="button" class="rounded border px-3 py-2 text-xs font-bold" data-combined-id="${escapeHtml(row.id)}" data-combined-action="reject">Reject</button>
          </div>`}
        </article>`).join("") : '<p class="text-sm text-slate-600">No online payments to review.</p>';
      } catch (error) {
        list.textContent = error.message;
      }
    }

    document.getElementById("combined-payments-list").addEventListener("click", async event => {
      const button = event.target.closest("[data-combined-id]");
      if (!button) return;
      const action = button.dataset.combinedAction;
      const label = action === "approve" ? "Approve this online transfer after verifying the amount and transaction ID?" : "Reject this payment proof?";
      if (!await appConfirm(label, { okText: action === "approve" ? "Approve" : "Reject" })) return;
      button.disabled = true;
      try {
        const res = await fetch(`/api/fees/combined-payments/${encodeURIComponent(button.dataset.combinedId)}`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not review payment.");
        await loadFees();
      } catch (error) {
        alert(error.message);
      } finally {
        button.disabled = false;
      }
    });

    async function tfSavePackages(id, body) {
      const res = await fetch(`/api/test-sessions/${encodeURIComponent(id)}/packages`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not save the packages.");
      return data;
    }

    async function tfPatch(id, body) {
      const res = await fetch(`/api/test-fees/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not update.");
      return data;
    }

    document.addEventListener("click", async (ev) => {
      const b = ev.target.closest("[data-tf-act]");
      if (!b) return;
      const id = b.dataset.id, act = b.dataset.tfAct;
      try {
        if (act === "paid") {
          const f = await appForm("Mark test fee paid", [{ key: "payment_method", label: "Payment method", type: "select", value: "CASH", options: [{ value: "CASH", label: "Cash" }, { value: "JAZZCASH", label: "JazzCash" }, { value: "EASYPAISA", label: "EasyPaisa" }] }], { okText: "Mark paid" });
          if (!f) return;
          await tfPatch(id, { status: "PAID", payment_method: f.payment_method });
        } else if (act === "unpaid") { await tfPatch(id, { status: "PENDING" });
        } else if (act === "waive") {
          if (!await appConfirm("Waive this test fee? It will disappear from the parent's view.", { okText: "Waive" })) return;
          await tfPatch(id, { status: "WAIVED" });
        } else if (act === "edit") {
          const cur = (window.__testFeesCache || []).find(x => x.id === id); if (!cur) return;
          const [m1, m2] = tfThisAndNext();
          const months = Array.from(new Set([cur.billing_month, m1, m2]));
          const f = await appForm("Edit test fee", [
            { key: "amount", label: "Amount (Rs.)", type: "number", value: cur.amount, required: true, min: 1 },
            { key: "due_date", label: "Due date", type: "date", value: cur.due_date, required: true },
            { key: "billing_month", label: "Shows in month", type: "select", value: cur.billing_month, options: months.map(m => ({ value: m, label: tfMonthLabel(m) })) }
          ]);
          if (!f) return;
          await tfPatch(id, { amount: Number(f.amount), due_date: f.due_date, billing_month: f.billing_month });
        } else if (act === "delete") {
          if (!await appConfirm("Delete this test fee?", { okText: "Delete" })) return;
          const res = await fetch(`/api/test-fees/${encodeURIComponent(id)}`, { method: "DELETE" });
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || "Could not delete.");
        } else if (act === "del-session") {
          if (!await appConfirm("Delete this test session? Unpaid fees created for it are removed; paid ones are kept.", { okText: "Delete" })) return;
          const url = `/api/test-sessions/${encodeURIComponent(id)}`;
          let res = await fetch(url, { method: "DELETE" });
          let data = await res.json().catch(() => ({}));
          if (res.status === 409 && data.needs_confirm) {
            const money = Number(data.total || 0).toLocaleString("en-PK");
            const fees = data.unpaid_fees === 1 ? "1 unpaid fee" : `${data.unpaid_fees} unpaid fees`;
            const fams = data.families === 1 ? "1 family" : `${data.families} families`;
            if (!await appConfirm(`This session has ${fees} (Rs. ${money}) for ${fams}. Some may already have been told the fee was added. Delete the session and remove these fees?`, { okText: "Delete and remove fees" })) return;
            const notify = await appConfirm(`Send ${fams} a notification that the test fee was removed?`, { okText: "Yes, notify", cancelText: "No, just remove", danger: false });
            res = await fetch(`${url}?remove_unpaid=1${notify ? "&notify=1" : ""}`, { method: "DELETE" });
            data = await res.json().catch(() => ({}));
          }
          if (!res.ok) throw new Error(data.error || "Could not delete the session.");
        } else if (act === "enrol") {
          await openSessionRoster(id); return;
        } else if (act === "edit-session") {
          await editTestSession(id); return;
        } else if (act === "notify-session") {
          const again = (window.__testSessionsCache || []).find(x => x.id === id)?.announced_at;
          if (!await appConfirm(again ? "Parents were already told about this test. Send the alert again?" : "Send every family with a child in this test an alert now?", { okText: "Send" })) return;
          const res = await fetch(`/api/test-sessions/${encodeURIComponent(id)}/notify`, { method: "POST" });
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || "Could not send.");
          alert(`Sent to ${data.families} ${data.families === 1 ? "family" : "families"}.`);
        } else if (act === "enable-option") {
          const res = await fetch("/api/fee-plan/parent-options", { method: "PUT", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ [b.dataset.option]: true }) });
          if (!res.ok) throw new Error((await res.json()).error || "Could not turn it on.");
        } else if (act === "pkg-toggle") {
          await tfSavePackages(id, { show_to_parents: b.checked });
        } else if (act === "pkg-edit") {
          await editSessionPackages(id);
        }
        loadTestFees();
      } catch (e) { alert(e.message || "Something went wrong."); }
    });

    async function fetchActiveStudentOptions() {
      const res = await fetch("/api/students", { cache: "no-store" });
      const rows = res.ok ? await res.json() : [];
      return rows.filter(s => s.is_active !== false).map(s => ({
        value: s.id,
        class_level: s.class_level,
        label: `${s.name} — ${s.class_level}${s.families?.guardian_name ? " (" + s.families.guardian_name + ")" : ""}`
      }));
    }

    // ---------- Themed sheet used by the test-session, package and parent-request screens ----------
    function pearlSheet({ title, subtitle = "", body, okText = "Save", wide = false, danger = false, onMount, onSubmit }) {
      return new Promise(resolve => {
        const prevFocus = document.activeElement;
        const overlay = document.createElement("div");
        overlay.className = "fixed inset-0 z-[9000] flex items-end sm:items-center justify-center bg-slate-900/50 p-0 sm:p-4";
        overlay.innerHTML = `<form class="pearl-sheet flex max-h-[94vh] w-full ${wide ? "sm:max-w-2xl" : "sm:max-w-lg"} flex-col rounded-t-2xl sm:rounded-2xl border border-slate-200 bg-white shadow-2xl" novalidate>
          <div class="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
            <div class="min-w-0"><h3 class="text-base font-extrabold text-slate-900">${escapeHtml(title)}</h3>
              ${subtitle ? `<p class="mt-0.5 text-xs text-slate-500">${subtitle}</p>` : ""}</div>
            <button type="button" data-sheet-cancel aria-label="Close" class="rounded-lg px-2 py-1 text-slate-500 hover:bg-slate-100"><i class="fa-solid fa-xmark"></i></button>
          </div>
          <div class="flex-1 space-y-5 overflow-y-auto px-5 py-4">${body}</div>
          <div class="flex items-center justify-end gap-2 border-t border-slate-100 px-5 py-3">
            <p data-sheet-error role="alert" class="mr-auto text-xs font-semibold text-rose-600"></p>
            <button type="button" data-sheet-cancel class="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-bold text-slate-700 hover:bg-slate-50">Cancel</button>
            <button type="submit" class="rounded-xl ${danger ? "bg-rose-600 hover:bg-rose-700" : "bg-indigo-700 hover:bg-indigo-800"} px-4 py-2 text-sm font-bold text-white disabled:opacity-60">${escapeHtml(okText)}</button>
          </div>
        </form>`;
        const form = overlay.querySelector("form");
        const error = form.querySelector("[data-sheet-error]");
        const close = value => {
          overlay.remove();
          document.removeEventListener("keydown", onKey, true);
          try { prevFocus?.focus?.(); } catch (_) {}
          resolve(value);
        };
        const onKey = event => { if (event.key === "Escape") { event.stopPropagation(); close(null); } };
        document.addEventListener("keydown", onKey, true);
        form.querySelectorAll("[data-sheet-cancel]").forEach(button => button.onclick = () => close(null));
        form.addEventListener("submit", async event => {
          event.preventDefault();
          error.textContent = "";
          const submit = form.querySelector("button[type=submit]");
          submit.disabled = true;
          try {
            const value = onSubmit ? await onSubmit(form) : true;
            if (value !== undefined) close(value);
          } catch (err) {
            error.textContent = err.message || "Something went wrong.";
          } finally {
            submit.disabled = false;
          }
        });
        document.body.appendChild(overlay);
        onMount?.(form);
        form.querySelector("input:not([type=hidden]),select,textarea")?.focus();
      });
    }

    const tfMoney = amount => `Rs. ${Number(amount || 0).toLocaleString("en-PK")}`;
    const tfSection = (step, title, hint = "") => `<div><h4 class="text-xs font-extrabold uppercase tracking-wide text-slate-500">${step ? `<span class="mr-1 text-indigo-700">${step}</span>` : ""}${escapeHtml(title)}</h4>
      ${hint ? `<p class="mt-0.5 text-xs text-slate-500">${hint}</p>` : ""}</div>`;
    const tfInput = "w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100";
    function tfChips(name, options, checked) {
      return `<div class="flex flex-wrap gap-1.5" data-chips="${escapeHtml(name)}">${options.map(option => `<label class="cursor-pointer">
        <input type="checkbox" name="${escapeHtml(name)}" value="${escapeHtml(option)}" class="peer sr-only" ${checked.includes(option) ? "checked" : ""}>
        <span class="tf-chip inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-xs font-semibold transition">${escapeHtml(option)}</span>
      </label>`).join("")}</div>`;
    }
    function tfSwitch(name, label, checked, hint = "", attrs = "") {
      return `<label class="flex cursor-pointer items-start gap-3">
        <input type="checkbox" name="${escapeHtml(name)}" class="peer sr-only" ${checked ? "checked" : ""} ${attrs}>
        <span class="relative mt-0.5 h-5 w-9 shrink-0 rounded-full bg-slate-300 transition after:absolute after:left-0.5 after:top-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:shadow after:transition peer-checked:bg-emerald-600 peer-checked:after:translate-x-4 peer-focus-visible:ring-2 peer-focus-visible:ring-emerald-300"></span>
        <span class="min-w-0"><span class="block text-sm font-semibold text-slate-800">${escapeHtml(label)}</span>${hint ? `<span class="block text-xs text-slate-500">${hint}</span>` : ""}</span>
      </label>`;
    }
    const tfChecked = (form, name) => Array.from(form.querySelectorAll(`input[name="${name}"]:checked`), box => box.value);

    function tfPackageRow({ key, name, price, offered, hint, editableName = false, subjects = null, subjectOptions = [], removable = false }) {
      return `<div class="rounded-xl border border-slate-200 bg-slate-50 p-3" data-pkg-row="${escapeHtml(key)}">
        <div class="flex flex-wrap items-center gap-3">
          <label class="flex cursor-pointer items-center" title="Offer this package">
            <input type="checkbox" data-pkg-offer class="peer sr-only" ${offered ? "checked" : ""}>
            <span class="relative h-5 w-9 rounded-full bg-slate-300 transition after:absolute after:left-0.5 after:top-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:shadow after:transition peer-checked:bg-emerald-600 peer-checked:after:translate-x-4"></span>
          </label>
          <div class="min-w-0 flex-1">
            ${editableName ? `<input data-pkg-name value="${escapeHtml(name)}" placeholder="Package name, e.g. Science package" class="${tfInput} py-1.5 font-semibold">`
              : `<p class="text-sm font-bold text-slate-900">${escapeHtml(name)}</p>`}
            ${hint ? `<p class="mt-0.5 text-xs text-slate-500">${hint}</p>` : ""}
          </div>
          <div class="flex items-center gap-1.5">
            <span class="text-xs font-bold text-slate-500">Rs.</span>
            <input data-pkg-price type="number" min="1" step="1" value="${price ?? ""}" placeholder="Price" class="${tfInput} w-28 py-1.5 text-right font-bold" aria-label="${escapeHtml(name || "Package")} price">
          </div>
          ${removable ? `<button type="button" data-pkg-remove class="rounded-lg px-2 py-1 text-rose-600 hover:bg-rose-50" aria-label="Remove package"><i class="fa-solid fa-trash"></i></button>` : ""}
        </div>
        ${subjects ? `<div class="mt-2 pl-12">${tfChips(`pkg-subjects-${key}`, subjectOptions, subjects)}</div>` : ""}
      </div>`;
    }

    function tfReadPackageRow(form, key) {
      const row = form.querySelector(`[data-pkg-row="${key}"]`);
      if (!row) return null;
      return { offered: row.querySelector("[data-pkg-offer]").checked, price: row.querySelector("[data-pkg-price]").value.trim(),
        name: row.querySelector("[data-pkg-name]")?.value.trim(), subjects: tfChecked(row, `pkg-subjects-${key}`) };
    }

    function tfValidPrice(value, label) {
      if (value === "" || !(Number(value) > 0)) throw new Error(`Enter a price for ${label}.`);
      return Number(value);
    }

    const TF_TEMPLATES = [[1000, 1800], [1350, 2200], [1500, 2200], [2000, 2200]];
    const TF_SCIENCE = ["Maths", "Physics", "Chemistry", "Computer", "Biology"];

    async function tfParentPackagesSwitchHtml() {
      try {
        const res = await fetch("/api/fee-plan/parent-options", { cache: "no-store" });
        const data = await res.json();
        if (res.ok && data.options.show_packages) return "";
      } catch (_) {}
      return `<div class="flex flex-wrap items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" data-global-off>
        <i class="fa-solid fa-circle-info"></i><span class="flex-1">The Packages tab is switched off for all parents. Parents will not see this test until it is on.</span>
        <button type="button" data-global-on class="rounded-lg bg-amber-600 px-2.5 py-1 font-bold text-white">Switch on</button></div>`;
    }
    function tfWireGlobalSwitch(form) {
      form.querySelector("[data-global-on]")?.addEventListener("click", async event => {
        const button = event.currentTarget;
        button.disabled = true;
        const res = await fetch("/api/fee-plan/parent-options", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ show_packages: true }) });
        if (res.ok) form.querySelector("[data-global-off]").outerHTML = '<p class="rounded-xl bg-emerald-50 px-3 py-2 text-xs font-semibold text-emerald-800"><i class="fa-solid fa-check mr-1"></i>Packages tab is on for parents.</p>';
        else button.disabled = false;
      });
    }

    // "Who gets the fee now?" list in the New test session sheet.
    function tfWireRoster(form) {
      const list = form.querySelector("[data-roster-list]"), hint = form.querySelector("[data-roster-hint]");
      let candidates = [], touched = false, loadedFor = "";
      const autoMode = () => form.elements.package_mode.value === "TOPUP" || (form.elements.package_mode.value === "NONE" && form.elements.compulsory?.checked);
      const writeHint = () => {
        hint.textContent = autoMode()
          ? "Everyone below gets the fee. Untick anyone who should not (they pay nothing and see nothing)."
          : "Nobody is charged automatically: parents ask for the test and you approve. Tick a student to add their fee right now.";
      };
      const render = () => {
        const kept = new Set(tfChecked(form, "roster"));
        list.innerHTML = candidates.length ? candidates.map(c => {
          const on = touched ? kept.has(c.student_id) : autoMode() && c.type === "TUITION";
          return `<label class="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-slate-50">
            <input type="checkbox" name="roster" value="${escapeHtml(c.student_id)}" ${on ? "checked" : ""} class="h-4 w-4 accent-indigo-700">
            <span class="min-w-0 flex-1 truncate font-semibold text-slate-800">${escapeHtml(c.name)}</span>
            <span class="text-xs text-slate-500">${escapeHtml(c.class_level)}${c.type === "TEST_ONLY" ? " · test-only" : ""}${c.family_name ? " · " + escapeHtml(c.family_name) : ""}</span></label>`;
        }).join("") : '<p class="px-2 py-3 text-xs text-slate-500">Choose a class to see its students.</p>';
        writeHint();
      };
      const load = async () => {
        const classes = tfChecked(form, "classes");
        const key = classes.join(",");
        if (key === loadedFor) return;
        loadedFor = key;
        if (!classes.length) { candidates = []; render(); return; }
        try {
          const res = await fetch(`/api/test-sessions/candidates?classes=${encodeURIComponent(key)}`, { cache: "no-store" });
          candidates = res.ok ? await res.json() : [];
        } catch (_) { candidates = []; }
        render();
      };
      form.addEventListener("change", event => {
        if (event.target.name === "classes") load();
        else if (event.target.name === "roster") touched = true;
        else if (event.target.name === "compulsory") render();
      });
      form.addEventListener("rosterModeChange", render);
      load();
    }

    // Islamiat is for 9th and 1st Year, Pak Studies for 10th and 2nd Year (the class's "religion" in the fee plan).
    // Only subjects some selected class takes are shown; ticked ones that no longer apply are dropped with a note.
    function tfWireSubjects(form, planClasses) {
      const religious = ["Islamiat", "Pak Studies"];
      const blocked = c => { const r = planClasses?.[c]?.religion; return r ? religious.filter(x => x !== r) : []; };
      const host = form.querySelector('[data-chips="subjects"]');
      if (!host) return;
      const note = document.createElement("p");
      note.className = "hidden text-xs font-semibold text-amber-700"; note.setAttribute("role", "status");
      host.after(note);
      const dropped = new Set();
      const apply = () => {
        const classes = tfChecked(form, "classes");
        const messages = [];
        host.querySelectorAll("label").forEach(label => {
          const input = label.querySelector("input"), subject = input.value;
          if (!religious.includes(subject)) return;
          const takers = classes.filter(c => !blocked(c).includes(subject));
          const show = !classes.length || takers.length > 0;
          label.classList.toggle("hidden", !show);
          if (!show && input.checked) {
            input.checked = false; dropped.add(subject);
            messages.push(`${subject} was unticked because ${classes.join(", ")} ${classes.length > 1 ? "do" : "does"} not take it.`);
          } else if (show && dropped.has(subject)) { input.checked = true; dropped.delete(subject); }
          const mixed = classes.length > 1 && takers.length > 0 && takers.length < classes.length;
          label.querySelector(".tf-chip").textContent = subject + (mixed ? ` · ${takers.join(", ")} only` : "");
        });
        note.textContent = messages.join(" ");
        note.classList.toggle("hidden", !messages.length);
      };
      form.addEventListener("change", event => { if (event.target.name === "classes") apply(); });
      apply();
    }

    async function openNewTestSession() {
      try {
        const setRes = await fetch("/api/fee-plan/settings", { cache: "no-store" });
        const settings = await setRes.json();
        if (!setRes.ok) throw new Error(settings.error || "Could not load test settings.");
        const classNames = Array.from(new Set([...Object.keys((settings.plan && settings.plan.classes) || {}), ...(typeof session !== "undefined" && session && session.classes || [])]));
        const subjects = Array.from(new Set(settings.test_prices.flatMap(prices =>
          [...Object.keys(prices.member.rates), ...Object.keys(prices.walkin.rates)]))).sort();
        const packageClasses = [];
        classNames.sort((a, b) => (settings.classes || []).indexOf(a) - (settings.classes || []).indexOf(b));
        const [m1, m2] = tfThisAndNext();
        const globalNote = await tfParentPackagesSwitchHtml();
        const body = `
          <section class="space-y-3">${tfSection("1", "Test details")}
            <div class="grid gap-3 sm:grid-cols-3">
              <label class="sm:col-span-3 text-xs font-semibold text-slate-600">Title<input name="title" required maxlength="120" placeholder="e.g. January Mock Test" class="${tfInput} mt-1"></label>
              <label class="sm:col-span-2 text-xs font-semibold text-slate-600">Test date<input name="date" type="date" required min="${new Date().toISOString().slice(0, 10)}" class="${tfInput} mt-1"></label>
              <label class="text-xs font-semibold text-slate-600">Time<input name="time" maxlength="20" placeholder="4:00 PM" class="${tfInput} mt-1"></label>
            </div>
          </section>
          <section class="space-y-2">${tfSection("2", "Classes")}${tfChips("classes", classNames, packageClasses)}<p class="text-xs text-slate-500">Only classes ticked in Settings &rarr; Fee plan are listed. Quran classes are not offered for tests.</p></section>
          <section class="space-y-2">${tfSection("3", "Subjects in this test")}${tfChips("subjects", subjects, subjects)}</section>
          <section class="space-y-3" data-pk-section>${tfSection("4", "Packages parents can choose", "Turn a package off to hide it. The prices are what parents see.")}
            <p data-pk-example class="text-xs text-slate-500">Example only: Tuition + Test might be Rs. 1,000 and Test only Rs. 1,800. Type your own prices below. Nothing is filled in for you.</p>
            ${tfPackageRow({ key: "TUITION_TEST", name: "Tuition + Test", price: "", offered: true, hint: "For tuition students. Added to their fees as a separate test line." })}
            ${tfPackageRow({ key: "TEST_ONLY", name: "Test only", price: "", offered: true, hint: "For students who only sit the tests." })}
            ${tfPackageRow({ key: "SCIENCE", name: "", editableName: true, price: "", offered: false, hint: "Optional: one flat price for a group of subjects. Tick the subjects it covers.", subjects: [], subjectOptions: subjects })}
            <div class="rounded-xl border border-slate-200 p-3 space-y-2" data-pk-visible>
              ${tfSwitch("show_to_parents", "Show to parents now", false, "Leave off to set up first. You can switch it on later from the test card.")}
              ${tfSwitch("allow_pick", "Parents can untick subjects they don't need", false, "The price then adds up from each subject's share of the package (see “Subject split” on the test card).")}
              ${globalNote}
            </div>
          </section>
          <section class="space-y-2" data-roster-section>${tfSection("5", "Who gets the fee now?")}
            <p class="text-xs text-slate-500" data-roster-hint></p>
            <div data-roster-list class="max-h-56 space-y-1 overflow-y-auto rounded-xl border border-slate-200 p-2 text-sm"></div>
          </section>
          <section class="space-y-2">${tfSwitch("notify", "Tell parents about this test", true, "One phone alert and bell message per family: the test, its date and the fee or package to look at. Nothing is sent for a test that is hidden from parents; you can send it later.")}</section>
          <details class="rounded-xl border border-slate-200 p-3">
            <summary class="cursor-pointer text-sm font-bold text-slate-700">More options</summary>
            <div class="mt-3 space-y-3">
              <label class="block text-xs font-semibold text-slate-600">How the price applies
                <select name="package_mode" class="${tfInput} mt-1">
                  <option value="PACKAGES" selected>Packages: parents choose</option>
                  <option value="TOPUP">Top-up: one amount added to every tuition student</option>
                  <option value="NONE">Per-subject test prices (old way)</option>
                </select></label>
              <div data-auto-enroll class="hidden">${tfSwitch("compulsory", "Automatically add the fee for every tuition student", false)}</div>
              <div class="grid gap-3 sm:grid-cols-2">
                <label class="text-xs font-semibold text-slate-600">Show fees in
                  <select name="billing" class="${tfInput} mt-1"><option value="this">This month (${tfMonthLabel(m1)})</option><option value="next">Next month (${tfMonthLabel(m2)})</option></select></label>
                <label class="text-xs font-semibold text-slate-600">Fee due date<input name="due_date" type="date" class="${tfInput} mt-1"><span class="mt-0.5 block font-normal text-slate-500">Empty = each family's usual due day.</span></label>
              </div>
            </div>
          </details>`;
        const result = await pearlSheet({
          title: "New test session", subtitle: "Set up the test and its packages. Existing tuition fees are not changed.",
          body, okText: "Create test", wide: true,
          onMount(form) {
            tfWireSubjects(form, settings.plan?.classes);
            tfWireGlobalSwitch(form);
            const mode = form.elements.package_mode;
            tfWireRoster(form);
            const syncMode = () => {
              const value = mode.value;
              form.querySelector("[data-pk-section]").classList.toggle("hidden", value === "NONE");
              form.querySelector("[data-auto-enroll]").classList.toggle("hidden", value !== "NONE");
              for (const key of ["TEST_ONLY", "SCIENCE"]) form.querySelector(`[data-pkg-row="${key}"]`).classList.toggle("hidden", value === "TOPUP");
              form.querySelector("[data-pk-visible]").classList.toggle("hidden", value === "TOPUP");
              form.querySelector("[data-pk-example]").classList.toggle("hidden", value === "TOPUP");
              form.querySelector('[data-pkg-row="TUITION_TEST"] p').textContent = value === "TOPUP" ? "Top-up amount" : "Tuition + Test";
              form.dispatchEvent(new Event("rosterModeChange"));
            };
            mode.addEventListener("change", syncMode);
          },
          async onSubmit(form) {
            const el = form.elements;
            const title = el.title.value.trim();
            if (!title) throw new Error("Enter a title for the test.");
            if (!el.date.value) throw new Error("Choose the test date.");
            const classes = tfChecked(form, "classes"), chosen = tfChecked(form, "subjects");
            if (!classes.length) throw new Error("Choose at least one class.");
            if (!chosen.length) throw new Error("Choose at least one subject.");
            const payload = { title, date: el.date.value, time: el.time.value.trim(), classes, subjects: chosen,
              billing: el.billing.value, due_date: el.due_date.value, package_mode: el.package_mode.value,
              compulsory: el.package_mode.value === "NONE" && el.compulsory.checked };
            if (payload.package_mode !== "NONE") {
              const tuition = tfReadPackageRow(form, "TUITION_TEST"), testOnly = tfReadPackageRow(form, "TEST_ONLY"), science = tfReadPackageRow(form, "SCIENCE");
              payload.price_tuition_test = tfValidPrice(tuition.price, payload.package_mode === "TOPUP" ? "the top-up" : "Tuition + Test");
              if (payload.package_mode === "PACKAGES") {
                payload.price_test_only = tfValidPrice(testOnly.price, "Test only");
                payload.show_tuition_test = tuition.offered;
                payload.show_test_only = testOnly.offered;
                payload.show_to_parents = el.show_to_parents.checked;
                payload.allow_pick = el.allow_pick.checked;
                payload.bundles = [];
                if (science.offered) {
                  const scienceSubjects = science.subjects.filter(s => chosen.includes(s));
                  if (!science.name) throw new Error("Give the subject package a name.");
                  if (!scienceSubjects.length) throw new Error("Pick the subjects this package covers from the subjects in this test.");
                  payload.bundles.push({ name: science.name, subjects: scienceSubjects, price: tfValidPrice(science.price, "the subject package") });
                }
                if (!tuition.offered && !testOnly.offered && !payload.bundles.length) throw new Error("Offer at least one package.");
              }
            }
            payload.generate_fees = payload.package_mode === "TOPUP" || payload.compulsory;
            payload.student_ids = tfChecked(form, "roster");
            payload.notify = el.notify.checked;
            const res = await fetch("/api/test-sessions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "Could not create the test.");
            return { payload, data };
          },
        });
        if (!result) return;
        const { payload, data } = result;
        const skippedNote = (data.skipped || []).length
          ? ` ${data.skipped.length} student(s) got NO fee: ` + data.skipped.map(x => `${x.name} (${x.reason})`).join("; ") + "."
          : "";
        const excludedCount = (data.session?.excluded_student_ids || []).length;
        await alert(data.warning ? `Test saved. Fee generation needs attention. ${data.warning}` :
          payload.student_ids.length || excludedCount ? `Test created. ${data.fees_created} test fee(s) added for ${tfMonthLabel(data.billing_month)}.${excludedCount ? ` ${excludedCount} student(s) excluded.` : ""}${skippedNote} You can change who gets the fee any time from “Students” on the test card.` :
          payload.package_mode === "PACKAGES" ? (payload.show_to_parents ? "Test created. Parents of the chosen classes can now pick a package." :
            "Test created. It is hidden from parents until you switch on “Visible to parents” on its card.") :
          payload.generate_fees ? `Test created. ${data.fees_created} test fee(s) added for ${tfMonthLabel(data.billing_month)}.` :
          "Test created. No fees were added yet: this test is optional, so parents see a fee only after you use “Add students”, or after a parent applies and you approve.");
        loadTestFees();
      } catch (e) { alert(e.message || "Could not create the test."); }
    }

    function tfSplitEditor(s) {
      const pk = s.packages, parts = s.package_breakdown || {};
      const rows = [["TUITION_TEST", "Tuition + Test"], ["TEST_ONLY", "Test only"], ...(pk.bundles || []).map(b => [b.id, b.name])]
        .filter(([key]) => parts[key]);
      if (!rows.length) return "";
      return `<details class="rounded-xl border border-slate-200 p-3" data-split-editor>
        <summary class="cursor-pointer text-sm font-bold text-slate-700">Subject split <span class="font-normal text-slate-500">(automatic, adjust if you like)</span></summary>
        <p class="mt-1 text-xs text-slate-500">Each package price is divided by the test price list. Change a share to set your own split; the shares must add up to the package price. If you change a package price, the split goes back to automatic.</p>
        <div class="mt-2 space-y-3">${rows.map(([key, name]) => `<div data-split="${escapeHtml(key)}" data-price="${escapeHtml(parts[key].price)}">
          <p class="flex justify-between text-xs font-bold text-slate-800"><span>${escapeHtml(name)} · ${tfMoney(parts[key].price)}</span>
            <span data-split-sum class="text-emerald-700"></span></p>
          <div class="mt-1 grid gap-1.5 sm:grid-cols-2">${parts[key].lines.map(line => `<label class="flex items-center justify-between gap-2 rounded-lg bg-slate-50 px-2 py-1 text-xs">
            <span>${escapeHtml(line.subject)}</span><input type="number" min="0" step="1" data-split-line="${escapeHtml(line.subject)}" data-auto="${line.share}" value="${line.share}" class="${tfInput} w-24 py-1 text-right"></label>`).join("")}</div>
          ${parts[key].custom ? `<button type="button" data-split-reset class="mt-1 text-[11px] font-bold text-indigo-700">Back to automatic split</button>` : ""}
        </div>`).join("")}</div></details>`;
    }

    function tfWireSplitEditor(form) {
      const sync = block => {
        const sum = Array.from(block.querySelectorAll("[data-split-line]")).reduce((a, i) => a + (Number(i.value) || 0), 0);
        const price = Number(block.dataset.price);
        const out = block.querySelector("[data-split-sum]");
        out.textContent = sum === price ? "Adds up ✓" : `Adds up to ${tfMoney(sum)}, needs ${tfMoney(price)}`;
        out.className = sum === price ? "text-emerald-700" : "text-rose-600";
      };
      form.querySelectorAll("[data-split]").forEach(block => {
        sync(block);
        block.addEventListener("input", () => sync(block));
        block.querySelector("[data-split-reset]")?.addEventListener("click", () => {
          block.dataset.reset = "1";
          block.querySelectorAll("[data-split-line]").forEach(i => { i.value = i.dataset.auto; });
          sync(block);
        });
      });
    }

    function tfReadSplits(form, prices) {
      const out = {};
      form.querySelectorAll("[data-split]").forEach(block => {
        const key = block.dataset.split;
        if (!(key in prices) || Number(prices[key]) !== Number(block.dataset.price)) return; // price changed: back to automatic
        const inputs = Array.from(block.querySelectorAll("[data-split-line]"));
        const edited = inputs.some(i => String(i.value) !== String(i.defaultValue));
        const wasCustom = !!block.querySelector("[data-split-reset]");
        if (block.dataset.reset === "1" || (!edited && !wasCustom)) return;
        const amounts = Object.fromEntries(inputs.map(i => [i.dataset.splitLine, Number(i.value) || 0]));
        const sum = Object.values(amounts).reduce((a, b) => a + b, 0);
        if (sum !== Number(prices[key])) throw new Error(`The subject split must add up to ${tfMoney(prices[key])}.`);
        out[key] = amounts;
      });
      return out;
    }

    async function editSessionPackages(id) {
      const s = (window.__testSessionsCache || []).find(x => x.id === id);
      if (!s?.packages) return;
      const pk = s.packages;
      const subjects = s.subjects || [];
      let added = 0;
      const bundleRow = (b, key) => tfPackageRow({ key, name: b.name, price: b.price, offered: b.show !== false, editableName: true,
        subjects: b.subjects, subjectOptions: subjects, removable: true });
      const body = `
        <div class="space-y-3 rounded-xl border border-slate-200 p-3">${tfSwitch("show_to_parents", "Visible to parents", pk.show_to_parents === true,
          "When off, parents do not see this test in the Packages tab.")}
          ${tfSwitch("allow_pick", "Parents can untick subjects they don't need", pk.allow_pick === true,
          "The price then adds up from the subject split below.")}</div>
        <section class="space-y-2">${tfSection("", "Main packages")}
          ${tfPackageRow({ key: "TUITION_TEST", name: "Tuition + Test", price: pk.tuition_test_price, offered: pk.show_tuition_test !== false, hint: "For tuition students." })}
          ${tfPackageRow({ key: "TEST_ONLY", name: "Test only", price: pk.test_only_price, offered: pk.show_test_only !== false, hint: "For students who only sit the tests." })}
        </section>
        <section class="space-y-2">${tfSection("", "Subject packages", "e.g. Science test package. Students are only charged for the Computer or Biology they take.")}
          <div class="space-y-2" data-bundles>${(pk.bundles || []).map(b => bundleRow(b, b.id)).join("")}</div>
          <button type="button" data-add-bundle class="w-full rounded-xl border-2 border-dashed border-slate-300 py-2 text-sm font-bold text-slate-600 hover:border-indigo-300 hover:text-indigo-700"><i class="fa-solid fa-plus mr-1"></i>Add a subject package</button>
        </section>
        ${tfSplitEditor(s)}
        <p class="rounded-xl bg-slate-50 px-3 py-2 text-xs text-slate-600"><i class="fa-solid fa-lock mr-1"></i>Fees already added and requests already approved keep their old amounts.</p>`;
      const saved = await pearlSheet({
        title: "Edit packages", subtitle: `${escapeHtml(s.title)} · ${escapeHtml(s.date)}`, body, okText: "Save packages", wide: true,
        onMount(form) {
          form.querySelector("[data-add-bundle]").addEventListener("click", () => {
            added += 1;
            form.querySelector("[data-bundles]").insertAdjacentHTML("beforeend", bundleRow({ name: "", price: "", show: true,
              subjects: TF_SCIENCE.filter(x => subjects.includes(x)) }, `new${added}`));
            form.querySelector(`[data-pkg-row="new${added}"] [data-pkg-name]`).focus();
          });
          form.addEventListener("click", event => event.target.closest("[data-pkg-remove]")?.closest("[data-pkg-row]")?.remove());
          tfWireSplitEditor(form);
        },
        async onSubmit(form) {
          const tuition = tfReadPackageRow(form, "TUITION_TEST"), testOnly = tfReadPackageRow(form, "TEST_ONLY");
          const bundles = Array.from(form.querySelectorAll("[data-bundles] [data-pkg-row]"), row => {
            const key = row.dataset.pkgRow, b = tfReadPackageRow(form, key);
            if (!b.name) throw new Error("Give every subject package a name.");
            if (!b.subjects.length) throw new Error(`${b.name}: choose its subjects.`);
            return { ...(key.startsWith("new") ? {} : { id: key }), name: b.name, subjects: b.subjects,
              price: tfValidPrice(b.price, b.name), show: b.offered };
          });
          const splits = tfReadSplits(form, { TUITION_TEST: tuition.price, TEST_ONLY: testOnly.price,
            ...Object.fromEntries(bundles.filter(b => b.id).map(b => [b.id, b.price])) });
          return tfSavePackages(id, { show_to_parents: form.elements.show_to_parents.checked, allow_pick: form.elements.allow_pick.checked, splits,
            price_tuition_test: tfValidPrice(tuition.price, "Tuition + Test"), show_tuition_test: tuition.offered,
            price_test_only: tfValidPrice(testOnly.price, "Test only"), show_test_only: testOnly.offered, bundles });
        },
      });
      if (saved) await alert("Packages saved. Fees already added and requests already approved keep their old amounts.");
    }

    // One line on each test card saying whether parents can see it, and the one switch that is missing.
    function tfParentVisibility(s, packages, options) {
      const pk = s.packages;
      const box = (tone, icon, text, button) => `<p class="mt-3 flex flex-wrap items-center gap-2 rounded-xl border border-${tone}-200 bg-${tone}-50 px-3 py-2 text-xs text-${tone}-900"><i class="fa-solid ${icon}"></i><span class="min-w-0 flex-1">${text}</span>${button || ""}</p>`;
      if (packages) {
        if (!pk.show_to_parents) return box("slate", "fa-eye-slash", "Parents cannot see this test yet. Turn on <b>Visible to parents</b> above when you are ready.");
        if (!options.show_packages) return box("amber", "fa-triangle-exclamation", "Parents <b>cannot see the Packages tab</b> yet: the &ldquo;Packages tab for parents&rdquo; option is off.",
          '<button type="button" data-tf-act="enable-option" data-option="show_packages" class="min-h-[36px] rounded-lg border border-amber-500 bg-white px-3 py-1.5 font-bold text-amber-900 hover:bg-amber-100">Turn it on</button>');
        return box("emerald", "fa-circle-check", `Parents of ${escapeHtml((s.classes || []).join(", "))} see this in their <b>Packages</b> tab${pk.allow_pick ? " and can untick subjects" : ""}. A parent who already has a fee for it can also untick subjects or skip the test on that fee line, and you approve it under Parent requests.`);
      }
      if (s.compulsory || s.packages?.mode === "TOPUP") return box("slate", "fa-circle-info", "Added automatically for the students you chose. A parent can ask to skip it from the fee line, and you approve it under Parent requests.");
      if (!options.test_applications) return box("amber", "fa-triangle-exclamation", "Parents <b>cannot apply</b> for this test yet: &ldquo;Per-subject test applications&rdquo; is off.",
        '<button type="button" data-tf-act="enable-option" data-option="test_applications" class="min-h-[36px] rounded-lg border border-amber-500 bg-white px-3 py-1.5 font-bold text-amber-900 hover:bg-amber-100">Turn it on</button>');
      return box("emerald", "fa-circle-check", "Parents can apply for this test from their portal.");
    }

    function tfSessionCard(s, counts, options) {
      const d = new Date(s.date + "T00:00:00");
      const pk = s.packages;
      const packages = pk?.mode === "PACKAGES";
      const parts = s.package_breakdown || {};
      const tiles = packages ? [["TUITION_TEST", "Tuition + Test", pk.tuition_test_price, pk.show_tuition_test !== false],
        ["TEST_ONLY", "Test only", pk.test_only_price, pk.show_test_only !== false],
        ...(pk.bundles || []).map(b => [b.id, b.name, b.price, b.show !== false])] : [];
      const c = counts[s.id] || { PENDING: 0, APPROVED: 0, DECLINED: 0 };
      const past = s.date < new Date().toISOString().slice(0, 10);
      return `<article class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <div class="flex flex-wrap items-start gap-3">
          <div class="w-14 shrink-0 rounded-xl bg-indigo-50 py-1.5 text-center">
            <div class="text-[10px] font-bold uppercase text-indigo-700">${escapeHtml(isNaN(d) ? "" : d.toLocaleString("en-GB", { month: "short" }))}</div>
            <div class="text-xl font-black leading-tight text-slate-900">${escapeHtml(isNaN(d) ? "" : d.getDate())}</div>
          </div>
          <div class="min-w-0 flex-1">
            <h4 class="text-sm font-extrabold text-slate-900">${escapeHtml(s.title)}${past ? ' <span class="ml-1 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-bold text-slate-500">Done</span>' : ""}</h4>
            <p class="mt-0.5 text-xs text-slate-500">${escapeHtml(isNaN(d) ? s.date : d.toLocaleString("en-GB", { weekday: "long" }))}${s.time ? " · " + escapeHtml(s.time) : ""} · ${escapeHtml((s.classes || []).join(", "))}</p>
            <p class="mt-1 text-xs text-slate-600">${escapeHtml((s.subjects || []).join(" · "))}</p>
            ${packages && pk.allow_pick ? '<p class="mt-1 text-[11px] font-semibold text-indigo-700"><i class="fa-solid fa-list-check mr-1"></i>Parents can untick subjects; price adds up from the split</p>' : ""}
          </div>
          ${packages ? `<label class="flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2">
            <input type="checkbox" data-tf-act="pkg-toggle" data-id="${escapeHtml(s.id)}" class="peer sr-only" ${pk.show_to_parents ? "checked" : ""}>
            <span class="relative h-5 w-9 rounded-full bg-slate-300 transition after:absolute after:left-0.5 after:top-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:shadow after:transition peer-checked:bg-emerald-600 peer-checked:after:translate-x-4"></span>
            <span class="text-xs font-bold ${pk.show_to_parents ? "text-emerald-700" : "text-slate-600"}">${pk.show_to_parents ? "Visible to parents" : "Hidden from parents"}</span>
          </label>` : `<span class="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-bold text-slate-600">${pk?.mode === "TOPUP" ? "Top-up " + tfMoney(pk.tuition_test_price) : s.compulsory ? "Automatic enrollment" : "Optional enrollment"}</span>`}
        </div>
        ${tiles.length ? `<div class="mt-3 grid gap-2 sm:grid-cols-3">${tiles.map(([key, name, price, shown]) => {
          const split = parts[key];
          return `<div class="rounded-xl border ${shown ? "border-slate-200 bg-slate-50" : "border-dashed border-slate-300 bg-white opacity-70"} p-3">
            <div class="flex items-start justify-between gap-2"><p class="text-xs font-bold text-slate-700">${escapeHtml(name)}</p>
              <span class="text-[10px] font-bold ${shown ? "text-emerald-700" : "text-slate-500"}">${shown ? "Offered" : "Hidden"}</span></div>
            <p class="mt-1 text-lg font-black text-slate-900">${tfMoney(price)}</p>
            ${split ? `<details class="mt-1 text-[11px] text-slate-600"><summary class="cursor-pointer font-semibold text-indigo-700">Subject split</summary>
              <ul class="mt-1 space-y-0.5">${split.lines.map(l => `<li class="flex justify-between gap-2"><span>${escapeHtml(l.subject)}</span><span class="font-semibold">${tfMoney(l.share)}</span></li>`).join("")}</ul>
              <p class="mt-1 text-[10px] text-slate-500">${split.custom ? "Your own split." : `In proportion to the test price list (${tfMoney(split.list_total)}).`}</p></details>` : ""}
          </div>`;
        }).join("")}</div>` : ""}
        ${past ? "" : tfParentVisibility(s, packages, options)}
        <div class="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
          <p class="mr-auto text-xs text-slate-600">
            ${c.PENDING ? `<span class="mr-2 rounded-full bg-amber-100 px-2 py-0.5 font-bold text-amber-800">${c.PENDING} waiting</span>` : ""}
            ${c.APPROVED ? `<span class="mr-2">${c.APPROVED} approved</span>` : ""}
            <span>${s.fee_count} ${s.fee_count === 1 ? "fee" : "fees"} added</span></p>
          ${packages ? `<button type="button" data-tf-act="pkg-edit" data-id="${escapeHtml(s.id)}" class="rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-50"><i class="fa-solid fa-pen mr-1"></i>Edit packages</button>` : ""}
          <button type="button" data-tf-act="enrol" data-id="${escapeHtml(s.id)}" class="rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-50"><i class="fa-solid fa-user-plus mr-1"></i>Students</button>
          ${past ? "" : `<button type="button" data-tf-act="notify-session" data-id="${escapeHtml(s.id)}" title="${s.announced_at ? "Parents were told on " + escapeHtml(String(s.announced_at).slice(0, 10)) + ". Send again?" : "Parents have not been told yet."}" class="rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-50"><i class="fa-solid fa-bell mr-1"></i>${s.announced_at ? "Notify parents again" : "Notify parents"}</button>`}
          <button type="button" data-tf-act="edit-session" data-id="${escapeHtml(s.id)}" class="rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-xs font-bold text-indigo-700 hover:bg-indigo-50"><i class="fa-solid fa-pen-to-square mr-1"></i>Edit test</button>
          <button type="button" data-tf-act="del-session" data-id="${escapeHtml(s.id)}" class="rounded-lg px-2.5 py-1.5 text-xs font-bold text-rose-600 hover:bg-rose-50" aria-label="Delete test"><i class="fa-solid fa-trash"></i></button>
        </div>
      </article>`;
    }

    async function loadTestFees() {
      const tbody = document.getElementById("test-fees-tbody");
      const list = document.getElementById("test-sessions-list");
      if (!tbody) return;
      const month = document.getElementById("fee-month-picker")?.value || "";
      const caption = document.getElementById("test-fees-caption");
      if (caption) caption.textContent = month ? `Billed in ${tfMonthLabel(month)}` : "";
      try {
        const [feesRes, sessRes, reqRes] = await Promise.all([
          fetch(`/api/test-fees${month ? `?month=${encodeURIComponent(month)}` : ""}`, { cache: "no-store" }),
          fetch("/api/test-sessions", { cache: "no-store" }),
          fetch("/api/fee-plan/parent-options", { cache: "no-store" }),
        ]);
        const fees = feesRes.ok ? await feesRes.json() : [];
        const sessions = sessRes.ok ? await sessRes.json() : [];
        const reqData = reqRes.ok ? await reqRes.json() : {};
        const requests = reqData.requests || [];
        window.__parentOptions = reqData.options || {};
        const counts = {};
        for (const row of requests) {
          if (!row.session_id) continue;
          const c = counts[row.session_id] ||= { PENDING: 0, APPROVED: 0, DECLINED: 0 };
          c[row.status || "PENDING"] += 1;
        }
        window.__testSessionsCache = sessions;
        const today = new Date().toISOString().slice(0, 10);
        const upcoming = sessions.filter(s => s.date >= today);
        const shown = upcoming.length ? upcoming : sessions.slice(-3);
        list.innerHTML = shown.length ? shown.map(s => tfSessionCard(s, counts, window.__parentOptions || {})).join("")
          : `<div class="rounded-2xl border-2 border-dashed border-slate-300 px-4 py-8 text-center">
              <i class="fa-solid fa-clipboard-list text-2xl text-slate-400"></i>
              <p class="mt-2 text-sm font-bold text-slate-700">No tests yet</p>
              <p class="text-xs text-slate-500">Create a test to offer packages to parents.</p>
              <button type="button" onclick="openNewTestSession()" class="mt-3 rounded-xl bg-indigo-700 px-4 py-2 text-xs font-bold text-white"><i class="fa-solid fa-plus mr-1"></i>New test session</button>
            </div>`;
        tbody.innerHTML = fees.length ? fees.map(f => `<tr class="align-top">
            <td class="py-2.5 px-3"><b class="text-slate-900">${escapeHtml(f.student_name)}</b><br><span class="text-slate-500">${escapeHtml(f.family_name || "")}</span></td>
            <td class="py-2.5 px-3">${escapeHtml(f.title)}<br><span class="text-slate-500">${escapeHtml((f.subjects || []).join(", "))}</span></td>
            <td class="py-2.5 px-3 font-bold whitespace-nowrap">${tfMoney(f.amount)}</td>
            <td class="py-2.5 px-3 whitespace-nowrap">${escapeHtml(f.due_date || "")}</td>
            <td class="py-2.5 px-3"><span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${TF_STATUS_STYLE[f.status] || ""}">${escapeHtml(f.status)}</span></td>
            <td class="py-2.5 px-3 text-right whitespace-nowrap">
              ${f.status === "PAID" ? `<button type="button" data-tf-act="unpaid" data-id="${escapeHtml(f.id)}" class="rounded-md px-2 py-1 font-bold text-amber-700 hover:bg-amber-50">Mark unpaid</button>` : `<button type="button" data-tf-act="paid" data-id="${escapeHtml(f.id)}" class="rounded-md px-2 py-1 font-bold text-emerald-700 hover:bg-emerald-50">Mark paid</button>`}
              <button type="button" data-tf-act="edit" data-id="${escapeHtml(f.id)}" class="rounded-md px-2 py-1 font-bold text-indigo-700 hover:bg-indigo-50">Edit</button>
              ${f.status !== "WAIVED" ? `<button type="button" data-tf-act="waive" data-id="${escapeHtml(f.id)}" class="rounded-md px-2 py-1 font-bold text-slate-500 hover:bg-slate-100">Waive</button>` : ""}
              <button type="button" data-tf-act="delete" data-id="${escapeHtml(f.id)}" class="rounded-md px-2 py-1 font-bold text-rose-600 hover:bg-rose-50">Delete</button>
            </td></tr>`).join("")
          : `<tr><td colspan="6" class="py-6 text-center text-slate-500">No test fees billed in ${escapeHtml(month ? tfMonthLabel(month) : "this month")}. Fees for a later month show when you pick that month above.</td></tr>`;
        window.__testFeesCache = fees;
      } catch (e) {
        tbody.innerHTML = `<tr><td colspan="6" class="py-4 text-center text-rose-500">Could not load test fees.</td></tr>`;
      }
    }

    // ---------- Parent requests (top of the Fees tab) ----------
    function tfRequestPrice(row) {
      const s = (window.__testSessionsCache || []).find(x => x.id === row.session_id);
      const pk = s?.packages;
      if (row.picked_fee != null) return row.picked_fee;
      if (!pk || !row.package) return null;
      return row.package === "TUITION_TEST" ? pk.tuition_test_price : row.package === "TEST_ONLY" ? pk.test_only_price
        : (pk.bundles || []).find(b => b.id === row.package)?.price ?? null;
    }

    function setDefaultersOpen(open) {
      document.getElementById("defaulters-body")?.classList.toggle("hidden", !open);
      document.getElementById("defaulters-toggle")?.setAttribute("aria-expanded", String(open));
      document.getElementById("defaulters-chevron")?.classList.toggle("rotate-180", open);
      const label = document.getElementById("defaulters-label"); if (label) label.textContent = open ? "Hide" : "Show";
      try { localStorage.setItem("pearl-defaulters-open", open ? "1" : "0"); } catch (e) {}
    }
    function toggleDefaulters() {
      setDefaultersOpen(document.getElementById("defaulters-body").classList.contains("hidden"));
    }
    try { setDefaultersOpen(localStorage.getItem("pearl-defaulters-open") === "1"); } catch (e) {}

    function changeItem(row) {
      const skip = row.action === "skip";
      const sent = row.sent_at ? new Date(row.sent_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
      const reviewedOn = row.reviewed_at ? new Date(row.reviewed_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
      const detail = skip ? `Not sitting the test: fee of ${tfMoney(row.old_amount)} would be removed`
        : `Only ${escapeHtml((row.subjects || []).join(", "))}: ${tfMoney(row.old_amount)} becomes ${tfMoney(row.new_amount)}`;
      return `<li class="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
        <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-amber-100 text-xs font-bold text-amber-800">${escapeHtml(window.__reqInitials(row.student_name))}</div>
        <div class="min-w-0 flex-1">
          <p class="text-sm font-bold text-slate-900">${escapeHtml(row.student_name)} <span class="font-normal text-slate-500">· ${escapeHtml(row.session_title || "test")}</span></p>
          <p class="mt-0.5 text-xs text-slate-600"><span class="rounded-full bg-amber-50 px-2 py-0.5 font-bold text-amber-800">${skip ? "Skip test" : "Change subjects"}</span> ${detail}${sent ? ` · sent ${escapeHtml(sent)}` : ""}</p>
        </div>
        ${row.status === "APPROVED" ? `<span class="rounded-full bg-emerald-100 px-2.5 py-1 text-[11px] font-bold text-emerald-800"><i class="fa-solid fa-check mr-1"></i>Approved${reviewedOn ? " " + escapeHtml(reviewedOn) : ""}</span>`
          : row.status === "DECLINED" ? `<span class="rounded-full bg-rose-100 px-2.5 py-1 text-[11px] font-bold text-rose-800">Declined${reviewedOn ? " " + escapeHtml(reviewedOn) : ""}</span>`
          : `<div class="flex gap-2">
            <button type="button" data-fee-change="${escapeHtml(row.fee_id)}" data-action="approve" class="min-h-[40px] rounded-lg bg-indigo-700 px-3 py-2 text-xs font-bold text-white hover:bg-indigo-800">${skip ? "Remove fee" : "Approve"}</button>
            <button type="button" data-fee-change="${escapeHtml(row.fee_id)}" data-action="decline" class="min-h-[40px] rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100">Decline</button>
          </div>`}
      </li>`;
    }

    document.getElementById("parent-enrollment-requests").addEventListener("click", async event => {
      const button = event.target.closest("[data-fee-change]");
      if (!button) return;
      const row = (window.__parentRequests || []).find(r => r.kind === "TEST_FEE_CHANGE" && r.fee_id === button.dataset.feeChange);
      if (!row) return;
      const approve = button.dataset.action === "approve";
      const message = approve
        ? (row.action === "skip" ? `Remove ${row.student_name}'s test fee of ${tfMoney(row.old_amount)}? The fee is waived, not deleted, and you can still see it in Test fees.`
          : `Change ${row.student_name}'s fee from ${tfMoney(row.old_amount)} to ${tfMoney(row.new_amount)} for ${(row.subjects || []).join(", ")}?`)
        : `Decline this request? ${row.student_name}'s fee stays as it is and the parent is told.`;
      if (!await appConfirm(message, { okText: approve ? "Approve" : "Decline" })) return;
      try {
        const res = await fetch(`/api/test-fee-changes/${encodeURIComponent(row.fee_id)}/review`, { method: "POST",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: button.dataset.action }) });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not review this request.");
        await loadParentRequests();
        loadTestFees();
      } catch (error) {
        alert(error.message);
      }
    });

    function renderParentRequests(rows) {
      const list = document.getElementById("parent-enrollment-requests");
      const pending = rows.filter(row => !row.status || row.status === "PENDING")
        .sort((a, b) => String(a.sent_at || "").localeCompare(String(b.sent_at || "")));
      const reviewed = rows.filter(row => row.status === "APPROVED" || row.status === "DECLINED")
        .sort((a, b) => String(b.reviewed_at || b.approved_at || "").localeCompare(String(a.reviewed_at || a.approved_at || "")));
      const count = document.getElementById("parent-request-count");
      count.textContent = pending.length ? `${pending.length} waiting` : "All done";
      count.className = `rounded-full px-2.5 py-1 text-xs font-bold ${pending.length ? "bg-amber-100 text-amber-800" : "bg-emerald-100 text-emerald-800"}`;
      const badge = document.getElementById("fees-request-badge");
      if (badge) { badge.textContent = pending.length; badge.classList.toggle("hidden", !pending.length); }
      const initials = name => String(name || "?").split(/\s+/).filter(Boolean).slice(-2).map(w => w[0]).join("").toUpperCase();
      const item = row => {
        if (row.kind === "TEST_FEE_CHANGE") return changeItem(row);
        const price = row.status === "APPROVED" ? (row.test_fee ?? row.family_monthly_fee ?? row.monthly_fee) : tfRequestPrice(row);
        const what = row.package_label || parentRequestTypes[row.kind];
        const sent = row.sent_at ? new Date(row.sent_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
        const reviewedAt = row.reviewed_at || row.approved_at;
        const reviewedOn = reviewedAt ? new Date(reviewedAt).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
        return `<li class="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
          <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-indigo-100 text-xs font-bold text-indigo-700">${escapeHtml(initials(row.student_name))}</div>
          <div class="min-w-0 flex-1">
            <p class="text-sm font-bold text-slate-900">${escapeHtml(row.student_name)} <span class="font-normal text-slate-500">· ${escapeHtml(row.class_level)}</span></p>
            <p class="mt-0.5 text-xs text-slate-600"><span class="rounded-full bg-indigo-50 px-2 py-0.5 font-bold text-indigo-700">${escapeHtml(what)}${price != null ? " · " + tfMoney(price) : ""}</span>
              ${row.session_title ? ` for ${escapeHtml(row.session_title)}` : ` from ${escapeHtml(row.month)}`}${sent ? ` · sent ${escapeHtml(sent)}` : ""}</p>
            ${row.kind === "SUBJECTS" ? `<p class="mt-0.5 text-[11px] text-slate-500">${escapeHtml(row.subjects.join(", "))}</p>` : ""}
          </div>
          ${row.status === "APPROVED" ? `<span class="rounded-full bg-emerald-100 px-2.5 py-1 text-[11px] font-bold text-emerald-800"><i class="fa-solid fa-check mr-1"></i>Approved${reviewedOn ? " " + escapeHtml(reviewedOn) : ""}${row.fee_billing_month ? " · billed " + escapeHtml(tfMonthLabel(row.fee_billing_month)) : ""}</span>`
            : row.status === "DECLINED" ? `<span class="rounded-full bg-rose-100 px-2.5 py-1 text-[11px] font-bold text-rose-800" title="${escapeHtml(row.decline_note || "")}">Declined${reviewedOn ? " " + escapeHtml(reviewedOn) : ""}</span>`
            : `<div class="flex gap-2">
              <button type="button" data-review-key="${escapeHtml(row.student_id)}|${escapeHtml(row.session_id || "")}|${escapeHtml(row.month)}" data-action="approve" class="rounded-lg bg-indigo-700 px-3 py-2 text-xs font-bold text-white hover:bg-indigo-800">${row.kind === "SUBJECTS" ? "Approve for next month" : "Approve"}</button>
              ${row.kind !== "SUBJECTS" ? `<button type="button" data-review-key="${escapeHtml(row.student_id)}|${escapeHtml(row.session_id)}|${escapeHtml(row.month)}" data-action="decline" class="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100">Decline</button>` : ""}
            </div>`}
        </li>`;
      };
      window.__parentRequests = rows;
      window.__reqInitials = initials;
      const filter = window.__reqFilter || "PENDING";
      const groups = { PENDING: pending, APPROVED: reviewed.filter(r => r.status === "APPROVED"),
        DECLINED: reviewed.filter(r => r.status === "DECLINED"), ALL: [...pending, ...reviewed] };
      const tabs = [["PENDING", "Waiting"], ["APPROVED", "Approved"], ["DECLINED", "Declined"], ["ALL", "All"]];
      const empty = { PENDING: "No requests waiting. New package requests from parents appear here.",
        APPROVED: "No approved requests yet.", DECLINED: "No declined requests.", ALL: "No parent requests yet." }[filter];
      list.innerHTML = `<div class="mb-3 flex flex-wrap gap-1" role="group" aria-label="Filter requests">${tabs.map(([key, label]) =>
          `<button type="button" data-req-filter="${key}" aria-pressed="${filter === key}" class="rounded-lg px-3 py-1.5 text-xs font-bold ${filter === key ? "bg-indigo-700 text-white" : "text-indigo-700 hover:bg-indigo-50"}">${label} <span class="opacity-75">${groups[key].length}</span></button>`).join("")}</div>` +
        (groups[filter].length ? `<ul class="space-y-2">${groups[filter].map(item).join("")}</ul>`
          : `<p class="rounded-xl bg-slate-50 px-3 py-3 text-xs text-slate-600"><i class="fa-solid fa-inbox mr-1"></i>${empty}</p>`);
    }

    document.getElementById("parent-enrollment-requests").addEventListener("click", event => {
      const tab = event.target.closest("[data-req-filter]");
      if (!tab) return;
      window.__reqFilter = tab.dataset.reqFilter;
      renderParentRequests(window.__parentRequests || []);
    });

    async function loadParentRequests() {
      try {
        const [response, sessions, changesRes] = await Promise.all([fetch("/api/fee-plan/parent-options", { cache: "no-store" }),
          window.__testSessionsCache ? null : fetch("/api/test-sessions", { cache: "no-store" }),
          fetch("/api/test-fee-changes", { cache: "no-store" })]);
        if (!response.ok) throw new Error("Could not load parent requests.");
        if (sessions?.ok) window.__testSessionsCache = await sessions.json();
        const changes = changesRes.ok ? (await changesRes.json()).map(c => ({ ...c, kind: "TEST_FEE_CHANGE", month: "", class_level: "" })) : [];
        renderParentRequests([...(await response.json()).requests, ...changes]);
      } catch (error) {
        document.getElementById("parent-enrollment-requests").textContent = error.message;
      }
    }

    async function reviewPackageRequest(row, action) {
      const session = (window.__testSessionsCache || []).find(x => x.id === row.session_id);
      const price = tfRequestPrice(row);
      const [m1] = tfThisAndNext();
      const testMonth = (session?.date || "").slice(0, 7);
      const summary = `<div class="rounded-xl bg-slate-50 p-3 text-sm">
          <p class="font-bold text-slate-900">${escapeHtml(row.student_name)} · ${escapeHtml(row.class_level)}</p>
          <p class="mt-0.5 text-slate-700">${escapeHtml(row.package_label || parentRequestTypes[row.kind])}${price != null ? ` · <b>${tfMoney(price)}</b>` : ""}</p>
          <p class="text-xs text-slate-500">${escapeHtml(row.session_title || "")}${session ? " · " + escapeHtml(session.date) : ""} · ${escapeHtml(row.subjects.join(", "))}</p></div>`;
      if (action === "decline") {
        return pearlSheet({ title: "Decline request", body: `${summary}
          <label class="block text-xs font-semibold text-slate-600">Message to the parent (optional)
            <textarea name="note" rows="2" maxlength="200" placeholder="e.g. Please call the office to discuss." class="${tfInput} mt-1"></textarea></label>
          <p class="text-xs text-slate-500">The parent gets a bell and phone notification. No fee is added.</p>`,
          okText: "Decline", danger: true,
          async onSubmit(form) {
            const res = await fetch("/api/fee-plan/test-application/review", { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ student_id: row.student_id, session_id: row.session_id, action: "decline", note: form.elements.note.value.trim() }) });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "Could not decline the request.");
            return data;
          } });
      }
      const monthOptions = Array.from(new Set([m1, testMonth].filter(Boolean)));
      return pearlSheet({ title: "Approve request", subtitle: "A separate test fee line is added. Tuition is not changed.", body: `${summary}
        <fieldset class="space-y-2"><legend class="text-xs font-semibold text-slate-600">Add the fee to</legend>
          ${monthOptions.map((m, i) => `<label class="flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 px-3 py-2 text-sm has-[:checked]:border-indigo-400 has-[:checked]:bg-indigo-50">
            <input type="radio" name="billing_month" value="${m}" ${i === 0 ? "checked" : ""}> ${escapeHtml(tfMonthLabel(m))}${m === m1 ? " (this month, parent sees it now)" : " (the test's month)"}</label>`).join("")}
        </fieldset>
        <label class="block text-xs font-semibold text-slate-600">Due date<input name="due_date" type="date" value="${escapeHtml(session?.date || "")}" min="${new Date().toISOString().slice(0, 10)}" class="${tfInput} mt-1"></label>
        ${row.package === "TEST_ONLY" || (!row.package && row.kind === "TEST_ONLY") ? `<details class="rounded-xl border border-slate-200 p-3"><summary class="cursor-pointer text-xs font-bold text-slate-700">Remove a tuition share (optional)</summary>
          <label class="mt-2 block text-xs text-slate-600">Amount to remove from this family's monthly tuition for the test month (Rs.). Leave empty to keep tuition as it is.
            <input name="tuition_share" type="number" min="0" class="${tfInput} mt-1"></label></details>` : ""}
        <p class="text-xs text-slate-500">The parent gets a bell and phone notification with the amount.</p>`,
        okText: price != null ? `Approve ${tfMoney(price)}` : "Approve",
        async onSubmit(form) {
          const payload = { student_id: row.student_id, session_id: row.session_id, action: "approve",
            billing_month: form.querySelector("input[name=billing_month]:checked")?.value, due_date: form.elements.due_date.value };
          const share = form.elements.tuition_share?.value;
          if (share) payload.tuition_share = share;
          const res = await fetch("/api/fee-plan/test-application/review", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
          const data = await res.json();
          if (!res.ok) throw new Error(data.error || "Could not approve the request.");
          return data;
        } });
    }

    document.getElementById("parent-enrollment-requests").addEventListener("click", async event => {
      const button = event.target.closest("[data-review-key]");
      if (!button) return;
      const [studentId, sessionId, month] = button.dataset.reviewKey.split("|");
      const action = button.dataset.action;
      const row = (window.__parentRequests || []).find(r => r.student_id === studentId && (r.session_id || "") === sessionId && (sessionId || r.month === month));
      if (!row) return;
      try {
        if (sessionId) {
          if (!await reviewPackageRequest(row, action)) return;
        } else {
          if (!await appConfirm("Approve these subjects and tuition from next month?", { okText: "Approve" })) return;
          const payload = { student_id: studentId, month, action };
          const send = async () => {
            const response = await fetch("/api/fee-plan/parent-options/approve", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
            return [response, await response.json()];
          };
          let [response, data] = await send();
          if (data.needs_family_total) {
            const agreed = await appForm("Set next month's family tuition", [
              { key: "total", label: "Total tuition for all children (Rs.)", type: "number", required: true },
            ], { okText: "Approve family total" });
            if (!agreed) return;
            payload.family_monthly_fee = agreed.total;
            [response, data] = await send();
          }
          if (!response.ok) throw new Error(data.error || "Could not review this request.");
        }
        await loadParentRequests();
        if (sessionId) loadTestFees();
      } catch (error) {
        alert(error.message);
      }
    });

    async function openSessionRoster(sessionId) {
      try {
        const res = await fetch(`/api/test-sessions/${encodeURIComponent(sessionId)}/roster`, { cache: "no-store" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not load the students.");
        const [m1, m2] = tfThisAndNext();
        const badge = r => {
          if (!r.in_classes) return `<span class="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800">Now in ${escapeHtml(r.class_level)}</span>`;
          if (r.status === "fee") return `<span class="rounded-full ${r.fee.status === "PAID" ? "bg-emerald-100 text-emerald-800" : "bg-indigo-100 text-indigo-800"} px-2 py-0.5 text-[10px] font-bold">${tfMoney(r.fee.amount)} · ${r.fee.status === "PAID" ? "Paid" : r.fee.in_review ? "Payment waiting" : "Unpaid"}</span>`;
          if (r.status === "excluded") return '<span class="rounded-full bg-slate-200 px-2 py-0.5 text-[10px] font-bold text-slate-700">Excluded</span>';
          if (r.status === "requested") return '<span class="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800">Parent applied</span>';
          return '<span class="rounded-full bg-sky-100 px-2 py-0.5 text-[10px] font-bold text-sky-800">Not included yet</span>';
        };
        const rows = data.students.map(r => {
          const locked = r.fee && (r.fee.status !== "PENDING" || r.fee.in_review);
          return `<label class="flex items-center gap-2 rounded-lg px-2 py-1.5 ${locked ? "opacity-70" : "cursor-pointer hover:bg-slate-50"}">
            <input type="checkbox" name="roster" value="${escapeHtml(r.student_id)}" data-status="${r.status}" ${r.status === "fee" ? "checked" : ""} ${locked ? "disabled" : ""} class="h-4 w-4 accent-indigo-700">
            <span class="min-w-0 flex-1 truncate font-semibold text-slate-800">${escapeHtml(r.name)}</span>
            <span class="text-xs text-slate-500">${escapeHtml(r.class_level)}${r.type === "TEST_ONLY" ? " · test-only" : ""}${r.family_name ? " · " + escapeHtml(r.family_name) : ""}</span>${badge(r)}</label>`;
        }).join("");
        const notYet = data.students.filter(r => r.in_classes && r.status === "not_yet").length;
        const result = await pearlSheet({
          title: `Students · ${data.session.title}`, wide: true, okText: "Save changes",
          subtitle: `${escapeHtml(data.session.classes.join(", "))}. Tick = gets the fee. Paid fees and fees in a waiting payment cannot be removed.`,
          body: `${notYet ? `<p class="rounded-xl bg-sky-50 px-3 py-2 text-xs font-semibold text-sky-800">${notYet} student(s) are in these classes but not included yet (they joined or changed class later). Tick them to add the fee.</p>` : ""}
            <div class="max-h-72 space-y-1 overflow-y-auto rounded-xl border border-slate-200 p-2 text-sm">${rows || '<p class="px-2 py-3 text-xs text-slate-500">No students in these classes.</p>'}</div>
            <div class="grid gap-3 sm:grid-cols-2">
              <label class="text-xs font-semibold text-slate-600">Show new fees in
                <select name="billing" class="${tfInput} mt-1"><option value="this">This month (${tfMonthLabel(m1)})</option><option value="next">Next month (${tfMonthLabel(m2)})</option></select></label>
              <label class="text-xs font-semibold text-slate-600">New fees due date<input name="due_date" type="date" class="${tfInput} mt-1"><span class="mt-0.5 block font-normal text-slate-500">Empty = each family's usual due day.</span></label>
            </div>`,
          async onSubmit(form) {
            const boxes = Array.from(form.querySelectorAll('input[name="roster"]:not(:disabled)'));
            const include = boxes.filter(b => b.checked && b.dataset.status !== "fee").map(b => b.value);
            const exclude = boxes.filter(b => !b.checked && b.dataset.status === "fee").map(b => b.value);
            if (!include.length && !exclude.length) return null;
            const send = confirmed => fetch(`/api/test-sessions/${encodeURIComponent(sessionId)}/roster`, { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ include, exclude, billing: form.elements.billing.value, due_date: form.elements.due_date.value, confirm_remove_unpaid: confirmed }) });
            let res = await send(false), body = await res.json();
            if (res.status === 409 && body.needs_confirm) {
              if (!await appConfirm(`This removes ${body.unpaid_fees} unpaid fee(s) (${tfMoney(body.total)}) from ${body.families} family(ies). Some may already have been told. Remove them?`, { okText: "Remove fees" })) return undefined;
              res = await send(true); body = await res.json();
            }
            if (!res.ok) throw new Error(body.error || "Could not save.");
            return body;
          },
        });
        if (!result) return;
        const notes = [...(result.refused || []).map(x => `${x.name} (${x.reason})`), ...(result.skipped || []).map(x => `${x.name} (${x.reason})`)];
        await alert(`${result.added} fee(s) added, ${result.removed} removed.${notes.length ? " Not changed: " + notes.join("; ") + "." : ""}`);
        loadTestFees();
      } catch (e) { alert(e.message || "Could not open the students list."); }
    }

    async function editTestSession(sessionId) {
      try {
        const [sessRes, setRes] = await Promise.all([fetch("/api/test-sessions", { cache: "no-store" }), fetch("/api/fee-plan/settings", { cache: "no-store" })]);
        const session = (await sessRes.json()).find(x => x.id === sessionId);
        const settings = await setRes.json();
        if (!session) throw new Error("Test not found.");
        const classNames = Array.from(new Set([...Object.keys((settings.plan && settings.plan.classes) || {}), ...(typeof session !== "undefined" && session && session.classes || [])]));
        const subjects = Array.from(new Set([...(settings.test_prices || []).flatMap(p => [...Object.keys(p.member.rates), ...Object.keys(p.walkin.rates)]), ...session.subjects])).sort();
        const result = await pearlSheet({
          title: `Edit test · ${session.title}`, wide: true, okText: "Save changes",
          subtitle: "Paid fees and invoices are never changed. If a change would touch unpaid fees you are asked first. Prices and packages: use “Edit packages”.",
          body: `<div class="grid gap-3 sm:grid-cols-3">
              <label class="sm:col-span-3 text-xs font-semibold text-slate-600">Title<input name="title" required maxlength="120" value="${escapeHtml(session.title)}" class="${tfInput} mt-1"></label>
              <label class="sm:col-span-2 text-xs font-semibold text-slate-600">Test date<input name="date" type="date" required value="${escapeHtml(session.date)}" class="${tfInput} mt-1"></label>
              <label class="text-xs font-semibold text-slate-600">Time<input name="time" maxlength="20" value="${escapeHtml(session.time || "")}" class="${tfInput} mt-1"></label>
              <label class="sm:col-span-3 text-xs font-semibold text-slate-600">Change the due date of unpaid fees (optional)<input name="due_date" type="date" class="${tfInput} mt-1"></label>
            </div>
            <section class="space-y-2">${tfSection("", "Classes")}${tfChips("classes", classNames, session.classes)}</section>
            <section class="space-y-2">${tfSection("", "Subjects in this test")}${tfChips("subjects", subjects, session.subjects)}</section>`,
          onMount(form) { tfWireSubjects(form, settings.plan?.classes); },
          async onSubmit(form) {
            const el = form.elements;
            const payload = { title: el.title.value.trim(), date: el.date.value, time: el.time.value.trim(),
              classes: tfChecked(form, "classes"), subjects: tfChecked(form, "subjects") };
            if (el.due_date.value) payload.due_date = el.due_date.value;
            if (!payload.classes.length) throw new Error("Choose at least one class.");
            if (!payload.subjects.length) throw new Error("Choose at least one subject.");
            const send = confirm => fetch(`/api/test-sessions/${encodeURIComponent(sessionId)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...payload, ...(confirm ? { confirm: true } : {}) }) });
            let res = await send(false), body = await res.json();
            if (res.status === 409 && body.needs_confirm) {
              const lines = [];
              if (body.remove_unpaid_fees) lines.push(`${body.remove_unpaid_fees} unpaid fee(s) of students in removed classes will be deleted.`);
              if (body.change_due_date) lines.push(`${body.change_due_date} unpaid fee(s) get the new due date.`);
              if (body.subjects_note) lines.push(body.subjects_note);
              if (!await appConfirm(lines.join(" ") + " Paid fees are not changed. Continue?", { okText: "Yes, save" })) return undefined;
              res = await send(true); body = await res.json();
            }
            if (!res.ok) throw new Error(body.error || "Could not save.");
            return body;
          },
        });
        if (!result) return;
        loadTestFees();
      } catch (e) { alert(e.message || "Could not edit the test."); }
    }

    async function openAddTestFee() {
      try {
        const options = await fetchActiveStudentOptions();
        const [m1, m2] = tfThisAndNext();
        const f = await appForm("Add test or additional fee", [
          { key: "student_id", label: "Student", type: "select", value: options[0]?.value, options },
          { key: "title", label: "Title", required: true, placeholder: "e.g. Mock Test Series" },
          { key: "amount", label: "Amount (Rs.)", type: "number", required: true, min: 1 },
          { key: "billing_month", label: "Show fee in", type: "select", value: m1, options: [{ value: m1, label: `This month (${tfMonthLabel(m1)})` }, { value: m2, label: `Next month (${tfMonthLabel(m2)})` }] },
          { key: "due_date", label: "Due date", type: "date", required: true }
        ], { okText: "Add fee" });
        if (!f) return;
        const res = await fetch("/api/test-fees", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...f, amount: Number(f.amount) }) });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not add the fee.");
        loadTestFees();
      } catch (e) { alert(e.message || "Could not add the fee."); }
    }


    // ---------- Admin alerts: push to this device + recent alerts list ----------
    const adminPush = (() => {
      const state = { supported: "serviceWorker" in navigator && "PushManager" in window && "Notification" in window, on: false, busy: false, unread: 0, note: "" };
      const b64 = key => { const pad = "=".repeat((4 - key.length % 4) % 4); const raw = atob((key + pad).replace(/-/g, "+").replace(/_/g, "/")); return Uint8Array.from([...raw].map(c => c.charCodeAt(0))); };
      async function registration() {
        let reg = await navigator.serviceWorker.getRegistration("/");
        if (!reg) reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => null);
        if (reg && !reg.active) reg = await Promise.race([navigator.serviceWorker.ready, new Promise(r => setTimeout(() => r(reg), 3500))]);
        return reg;
      }
      async function post(path, body) {
        const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        return [res, await res.json().catch(() => ({}))];
      }
      function render() {
        const html = !state.supported
          ? `<p class="rounded-lg bg-amber-50 px-2.5 py-2 text-[11px] font-semibold text-amber-900">This browser cannot show alerts. Open the admin app in Chrome, or add it to your Home Screen.</p>`
          : Notification.permission === "denied"
            ? `<p class="rounded-lg bg-amber-50 px-2.5 py-2 text-[11px] font-semibold text-amber-900">Alerts are blocked in this browser. Allow notifications for this site in the browser settings, then reload.</p>`
            : state.on
              ? `<div class="flex items-center justify-between gap-2 rounded-lg bg-emerald-50 px-2.5 py-2"><span class="text-[11px] font-bold text-emerald-800"><i class="fa-solid fa-circle-check mr-1"></i>Request alerts on for this device</span>
                  <button type="button" data-admin-push-act="off" class="min-h-[32px] rounded-md px-2 text-[11px] font-bold text-slate-600 hover:bg-white">Turn off</button></div>`
              : `<button type="button" data-admin-push-act="on" ${state.busy ? "disabled" : ""} class="min-h-[40px] w-full rounded-lg border border-indigo-300 bg-white px-2.5 py-2 text-[11px] font-bold text-indigo-800 hover:bg-indigo-50"><i class="fa-solid fa-bell mr-1"></i>${state.busy ? "Turning on…" : "Get an alert when a parent sends a request"}</button>`;
        const recent = `<button type="button" data-admin-push-act="recent" class="mt-1 min-h-[32px] w-full rounded-lg px-2 text-[11px] font-bold text-slate-600 hover:bg-slate-100"><i class="fa-solid fa-clock-rotate-left mr-1"></i>Recent alerts${state.unread ? ` <span class="ml-1 rounded-full bg-rose-600 px-1.5 py-0.5 text-[10px] text-white">${state.unread}</span>` : ""}</button>`;
        document.querySelectorAll("[data-admin-push]").forEach(el => { el.innerHTML = html + recent + (state.note ? `<p class="mt-1 text-[11px] font-semibold text-rose-700" role="status">${escapeHtml(state.note)}</p>` : ""); });
      }
      async function subscribe(forceNew) {
        const key = await (await fetch("/api/parent/push/public-key")).json().catch(() => ({}));
        if (!key.enabled || !key.public_key) throw new Error("Alerts are not set up on the server yet.");
        const reg = await registration();
        if (!reg) throw new Error("Could not start the alert service. Reload and try again.");
        let sub = await reg.pushManager.getSubscription();
        if (sub && forceNew) { await sub.unsubscribe().catch(() => {}); sub = null; }
        if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(key.public_key) });
        const [res, data] = await post("/api/admin/push/subscribe", { subscription: sub.toJSON() });
        if (!res.ok) throw new Error(data.error || "Could not save this device.");
        return sub;
      }
      async function check() {
        if (!state.supported || Notification.permission !== "granted") { state.on = false; return render(); }
        try {
          const reg = await registration();
          const sub = reg ? await reg.pushManager.getSubscription() : null;
          if (sub) {
            const [res, data] = await post("/api/admin/push/status", { endpoint: sub.endpoint });
            state.on = res.ok && data.subscribed === true;
            if (res.ok && !state.on) { await subscribe(false); state.on = true; }   // allowed already but not saved: save it quietly
          }
        } catch (_) { state.on = false; }
        render();
      }
      async function turnOn() {
        state.busy = true; state.note = ""; render();
        try {
          const permission = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
          if (permission !== "granted") throw new Error("Alerts were not allowed. Tap the button again and choose Allow.");
          await subscribe(false);
          state.on = true;
        } catch (error) { state.note = error.message; state.on = false; }
        state.busy = false; render();
      }
      async function turnOff() {
        try {
          const reg = await registration(); const sub = reg ? await reg.pushManager.getSubscription() : null;
          if (sub) { await post("/api/admin/push/unsubscribe", { endpoint: sub.endpoint }); await sub.unsubscribe().catch(() => {}); }
          state.on = false; state.note = "";
        } catch (error) { state.note = "Could not turn off. Try again."; }
        render();
      }
      async function recent() {
        const res = await fetch("/api/admin/notifications", { cache: "no-store" });
        const rows = res.ok ? await res.json() : [];
        try { localStorage.setItem("pearl-admin-alerts-seen", rows[0]?.created_at || ""); } catch (_) {}
        state.unread = 0; render();
        await pearlSheet({ title: "Recent alerts", subtitle: "The last requests and payments parents sent.", okText: "Close",
          body: rows.length ? `<ul class="space-y-2">${rows.map(r => `<li class="rounded-xl border border-slate-200 bg-slate-50 p-3"><p class="text-sm font-bold text-slate-900">${escapeHtml(r.title)}</p>
              <p class="text-xs text-slate-700">${escapeHtml(r.body)}</p><p class="mt-1 text-[11px] text-slate-500">${escapeHtml(new Date(r.created_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }))}</p></li>`).join("")}</ul>`
            : '<p class="rounded-xl bg-slate-50 px-3 py-3 text-xs text-slate-600">No alerts yet. When a parent sends a request or a payment you will see it here.</p>',
          async onSubmit() { return true; } });
      }
      async function refreshUnread() {
        try {
          const res = await fetch("/api/admin/notifications", { cache: "no-store" });
          if (!res.ok) return;
          const rows = await res.json(); const seen = localStorage.getItem("pearl-admin-alerts-seen") || "";
          state.unread = rows.filter(r => !seen || r.created_at > seen).length; render();
        } catch (_) {}
      }
      document.addEventListener("click", event => {
        const b = event.target.closest("[data-admin-push-act]"); if (!b) return;
        ({ on: turnOn, off: turnOff, recent })[b.dataset.adminPushAct]?.();
      });
      render(); check(); refreshUnread();
      setInterval(refreshUnread, 60000);
      navigator.serviceWorker?.addEventListener("message", event => {
        if (event.data?.type === "PUSH_RECEIVED") { refreshUnread(); try { loadParentRequests(); } catch (_) {} }
        if (event.data?.type === "PUSH_NOTIFICATION_CLICK") { try { switchTab("fees"); } catch (_) {} }
      });
      return { check, refreshUnread };
    })();
    if (/[?&]go=fees/.test(location.search)) setTimeout(() => { try { switchTab("fees"); } catch (_) {} }, 400);



let currentFeesList = [];
function showBillingView(view) {
  billingView = view;
  document.getElementById("billing-month-control")?.classList.toggle("hidden", view === "payments");
  document.querySelectorAll("[data-billing-view]").forEach(button => {
    const active = button.dataset.billingView === view;
    button.setAttribute("aria-pressed", String(active));
    button.classList.toggle("bg-indigo-700", active);
    button.classList.toggle("text-white", active);
    button.classList.toggle("text-indigo-700", !active);
    document.getElementById("billing-" + button.dataset.billingView)?.classList.toggle("hidden", !active);
  });
  if (view === "tests") loadTestFees();
  if (view === "payments") loadCombinedPayments();
}

// ======================= Pearl-specific admin additions =======================
let billingView = "tuition";
let pearlPlanClasses = [];
let notifiedTodayData = { date: "", families: [] };

function formatOrdinalDay(day) {
  const n = Number(day) || 0;
  const v = n % 100;
  const suffix = (v >= 11 && v <= 13) ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
  return `${n}${suffix}`;
}

async function loadPearlPlanClasses() {
  try {
    const res = await fetch("/api/fee-plan/settings", { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    pearlPlanClasses = Object.keys((data.plan && data.plan.classes) || {});
  } catch (_) {}
}

// ---------- Overdue families (collapsible) ----------
function renderDefaulters(list) {
  const box = document.getElementById("defaulters-alert-box");
  const tbody = document.getElementById("defaulters-tbody");
  const badge = document.getElementById("defaulter-badge");
  if (!box || !tbody) return;
  const rows = (list || []).filter(d => !d.test_only_family);
  box.classList.toggle("hidden", rows.length === 0);
  if (badge) badge.innerText = `${rows.length} ${rows.length === 1 ? "Family" : "Families"}`;
  tbody.innerHTML = rows.length
    ? rows.map(d => `
      <tr class="hover:bg-rose-100/50">
        <td class="py-2.5 px-2 font-bold">${escapeHtml(d.guardian_name)}<br><span class="text-slate-500 font-normal">${escapeHtml(d.guardian_phone || "")}</span></td>
        <td class="py-2.5 px-2">${(d.kids || []).map(escapeHtml).join("<br>")}</td>
        <td class="py-2.5 px-2 font-semibold">${formatOrdinalDay(d.due_day)}</td>
        <td class="py-2.5 px-2 font-bold text-rose-700">${d.days_overdue} day${d.days_overdue === 1 ? "" : "s"} late</td>
        <td class="py-2.5 px-2 font-bold">Rs. ${Number(d.balance_due ?? d.base_fee ?? 0).toLocaleString("en-PK")}</td>
        <td class="py-2.5 px-2 text-right"><button type="button" onclick="sendFeePushReminder('${d.family_id}', false)" class="px-2.5 py-1 rounded-lg bg-rose-600 hover:bg-rose-700 text-white font-bold text-[11px]"><i class="fa-solid fa-bell mr-1"></i>Remind</button></td>
      </tr>`).join("")
    : `<tr><td colspan="6" class="py-4 text-center text-emerald-600 font-semibold">No overdue families.</td></tr>`;
}

// ---------- Fee notifications already sent today ----------
const NOTIFIED_KIND = { tuition: "Tuition reminder", test_fee: "Test fee reminder" };
const NOTIFIED_RESULT = { sent: "Delivered to phone", in_app: "In the app only (no phone connected)", failed: "Could not deliver" };

function notifiedTime(iso) {
  try { return new Date(iso).toLocaleTimeString("en-PK", { hour: "numeric", minute: "2-digit", hour12: true, timeZone: "Asia/Karachi" }); }
  catch (_) { return ""; }
}

function notifiedChip(familyId) {
  const row = notifiedTodayData.families.find(f => f.family_id === familyId);
  if (!row) return "";
  const last = row.entries[0];
  return `<span class="px-2 py-1 rounded-full font-bold bg-sky-100 text-sky-800 text-[10px]" title="${escapeHtml(NOTIFIED_KIND[last.kind] || "Fee notification")}, ${escapeHtml(NOTIFIED_RESULT[last.result] || "")}"><i class="fa-solid fa-bell mr-0.5"></i>Notified ${escapeHtml(notifiedTime(last.at))}</span>`;
}

async function loadNotifiedToday() {
  const summary = document.getElementById("notified-today-summary");
  const body = document.getElementById("notified-today-body");
  if (!summary || !body) return;
  try {
    const res = await fetch("/api/fees/notified-today", { cache: "no-store" });
    if (!res.ok) throw new Error("failed");
    notifiedTodayData = await res.json();
  } catch (_) {
    summary.textContent = "Could not check today's notifications. Try again in a moment.";
    return;
  }
  const rows = notifiedTodayData.families || [];
  summary.textContent = rows.length
    ? `${rows.length} ${rows.length === 1 ? "family has" : "families have"} already been notified today. Tap to see who and when.`
    : "Nobody has been sent a fee notification yet today.";
  body.innerHTML = rows.length
    ? `<ul class="divide-y divide-slate-100">${rows.map(r => r.entries.map(e => `
        <li class="py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span class="font-bold text-slate-900">${escapeHtml(r.family_name || "Family")}</span>
          <span class="text-slate-600">${escapeHtml(NOTIFIED_KIND[e.kind] || "Fee notification")} · ${escapeHtml(notifiedTime(e.at))} · ${e.source === "auto" ? "Automatic" : "Sent by you"}</span>
          <span class="font-semibold ${e.result === "sent" ? "text-emerald-700" : e.result === "failed" ? "text-rose-700" : "text-amber-700"}">${escapeHtml(NOTIFIED_RESULT[e.result] || "")}</span>
        </li>`).join("")).join("")}</ul>`
    : `<p class="text-xs text-slate-500">Reminders sent from this page, and the automatic ones, will be listed here with the time.</p>`;
  if (typeof renderFeesTable === "function") renderFeesTable();
}

function toggleNotifiedToday() {
  const body = document.getElementById("notified-today-body");
  const open = body.classList.toggle("hidden") === false;
  document.getElementById("notified-today-toggle")?.setAttribute("aria-expanded", String(open));
  document.getElementById("notified-today-chevron")?.classList.toggle("rotate-180", open);
}

// ---------- Fee reminders: always check who was already notified today ----------
function _namesList(rows, max = 6) {
  const names = rows.slice(0, max).map(r => `${r.family_name} (${notifiedTime(r.last_at)})`);
  return names.join("\n") + (rows.length > max ? `\n…and ${rows.length - max} more` : "");
}

async function _postReminder(body) {
  const res = await fetch("/api/fees/send-reminder", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return [res, await res.json().catch(() => ({}))];
}

async function sendFeePushReminder(familyId, sendAll) {
  try {
    let sendAgain = false;
    if (sendAll) {
      const pv = await (await fetch("/api/fees/send-reminder/preview", { method: "POST" })).json();
      if (!pv.total_owing) { await appAlert("Nobody has an unpaid fee right now, so there is nobody to remind."); return; }
      const already = pv.already_notified_today || [];
      if (!already.length) {
        if (!await appConfirm(`Send a fee reminder to ${pv.would_send} ${pv.would_send === 1 ? "family" : "families"} who owe fees?`, { okText: "Send reminders", title: "Send fee reminders" })) return;
      } else if (pv.would_send > 0) {
        if (!await appConfirm(`${already.length} of ${pv.total_owing} families were already notified today:\n\n${_namesList(already)}\n\nThey will be skipped. Send to the other ${pv.would_send}?`, { okText: "Send to the others", title: "Some families already notified today" })) return;
      } else {
        if (!await appConfirm(`All ${pv.total_owing} families who owe fees were already notified today:\n\n${_namesList(already)}\n\nSend to them again anyway?`, { okText: "Send again", title: "Everyone was already notified today", danger: true })) return;
        sendAgain = true;
      }
    }
    let [res, d] = await _postReminder({ family_id: familyId, send_all: sendAll, send_again: sendAgain });
    if (res.status === 409 && d.already_notified) {
      const f = (d.families || [])[0] || {};
      if (!await appConfirm(`${f.family_name || "This family"} was already notified today at ${notifiedTime(f.last_at)} (${NOTIFIED_KIND[f.kind] || "fee notification"}).\n\nSend another one?`, { okText: "Send again", title: "Already notified today", danger: true })) return;
      [res, d] = await _postReminder({ family_id: familyId, send_all: sendAll, send_again: true });
    }
    if (!res.ok) { await appAlert(d.error || "Could not send fee reminders."); return; }
    const skipped = d.skipped_already_notified_today ? ` ${d.skipped_already_notified_today} already notified today ${d.skipped_already_notified_today === 1 ? "was" : "were"} skipped.` : "";
    const noPhone = d.no_subscription ? ` ${d.no_subscription} ${d.no_subscription === 1 ? "has" : "have"} no phone connected and will see it in the app.` : "";
    await appAlert(`Reminders sent: ${d.sent || 0} phone${d.sent === 1 ? "" : "s"} reached, ${d.targets || 0} ${d.targets === 1 ? "family" : "families"} processed.${noPhone}${skipped}`);
  } catch (e) {
    await appAlert("Could not send fee reminders. Check your connection and try again.");
  }
  loadNotifiedToday();
}

// ---------- Test subjects for one student (opens from the family drawer) ----------
function openStudentFeePlan(studentId, studentName) {
  return pearlSheet({
    title: `Test subjects for ${studentName}`,
    subtitle: "Choose the subjects this student normally takes. Tests will offer only these.",
    okText: "Save",
    body: `<div id="efp-subjects" class="grid grid-cols-2 gap-1.5 text-sm">Loading…</div>`,
    onMount() { loadStudentFeePlan(studentId); },
    async onSubmit() { await applyStudentFeePlan(); return true; },
  });
}

// ---------- New family: pricing mode ----------
function updateNewFamilyPricing() {
  const mode = document.getElementById("new-enrollment-mode")?.value || "LEGACY";
  const automatic = mode !== "LEGACY";
  const fee = document.getElementById("nf-monthly-fee");
  if (fee) {
    if (automatic && !fee.disabled) { fee.dataset.prev = fee.value; fee.value = "0"; }
    if (!automatic && fee.disabled) { fee.value = fee.dataset.prev || ""; }
    fee.disabled = automatic; fee.required = !automatic;
  }
  document.querySelectorAll("#nf-students-list .nf-st-subjects").forEach(el => el.classList.toggle("hidden", !automatic));
  document.getElementById("nf-pricing-hint")?.classList.toggle("hidden", !automatic);
}

// ---------- Help ----------
function filterHelp() {
  const q = (document.getElementById("help-search")?.value || "").trim().toLowerCase();
  let shown = 0;
  document.querySelectorAll("#help-sections .help-item").forEach(item => {
    const match = !q || item.textContent.toLowerCase().includes(q);
    item.classList.toggle("hidden", !match);
    if (q && match) item.open = true;
    if (match) shown++;
  });
  document.getElementById("help-empty")?.classList.toggle("hidden", shown > 0);
}

document.addEventListener("DOMContentLoaded", () => { loadPearlPlanClasses(); });
