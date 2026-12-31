// Seed rows, team menus, keyboard selection and drag-and-drop.

function projectedWins(team) {
  return Number(state.winTotals[team] ?? 0);
}

const PROJECTION_HELP_TEXT =
  "Teams are ordered by projected regular-season wins.";

function sortTeamsByProjection(teams) {
  return [...teams].sort(
    (a, b) => projectedWins(b) - projectedWins(a) || a.localeCompare(b),
  );
}

function renderSeedSelectors() {
  renderConferenceSeeds(CONFERENCES[0], elements.afcSeeds);
  renderConferenceSeeds(CONFERENCES[1], elements.nfcSeeds);
}

function completeSeedRow(row, selectedTeam, control, placeholder) {
  const logoSlot = document.createElement("span");
  logoSlot.className = "seed-logo-slot";
  if (selectedTeam) {
    const logo = createTeamLogo(selectedTeam, "seed-team-logo");
    logo.alt = "";
    logo.setAttribute("aria-hidden", "true");
    logoSlot.append(logo);
  }

  const name = document.createElement("span");
  name.className = "seed-team-name";
  name.textContent = selectedTeam || placeholder;

  const chevron = document.createElement("span");
  chevron.className = "seed-chevron";
  chevron.setAttribute("aria-hidden", "true");

  row.append(logoSlot, name, chevron, control);
  if (selectedTeam) {
    row.classList.add("has-team");
    setTeamRowColor(row, selectedTeam);
  }
}

function renderConferenceSeeds(conference, container) {
  cancelSeedDrag?.();
  if (IS_NBA) return renderNbaSeeds(conference, container);
  closeTeamCombobox();
  container.innerHTML = "";

  const divisionHeading = document.createElement("div");
  divisionHeading.className = "seed-group-heading";
  divisionHeading.innerHTML =
    "<strong>Division winners</strong>";
  container.appendChild(divisionHeading);

  const divisionGrid = document.createElement("div");
  divisionGrid.className = "division-winner-grid";
  DIVISION_ORDER.forEach((division) => {
    const field = document.createElement("div");
    field.className = "division-winner-field";

    const label = document.createElement("span");
    label.textContent = `${conference} ${division}`;

    const control = document.createElement("div");
    control.className = "logo-select-control";
    const selectedTeam = state.divisionWinners[conference][division];
    const button = document.createElement("button");
    button.type = "button";
    button.className = "division-combobox";
    button.dataset.conference = conference;
    button.dataset.division = division;
    if (selectedTeam) {
      const logo = createTeamLogo(selectedTeam, "select-team-logo");
      logo.alt = "";
      logo.setAttribute("aria-hidden", "true");
      button.appendChild(logo);
    } else {
      const placeholderLogo = document.createElement("span");
      placeholderLogo.className = "select-logo-placeholder";
      placeholderLogo.textContent = "—";
      button.appendChild(placeholderLogo);
    }
    const selectedName = document.createElement("span");
    selectedName.className = `division-combobox-name${selectedTeam ? "" : " is-placeholder"}`;
    selectedName.textContent = selectedTeam || `Select ${division} winner`;
    const chevron = document.createElement("span");
    chevron.className = "seed-chevron";
    chevron.setAttribute("aria-hidden", "true");
    button.append(selectedName, chevron);
    control.append(button);
    createTeamCombobox({
      anchor: control,
      button,
      id: `division-${conference.toLowerCase()}-${division.toLowerCase()}`,
      label: `${conference} ${division} winner`,
      placeholder: `Select ${division} winner`,
      selected: selectedTeam,
      groups: [{ teams: DIVISION_TEAMS[conference][division] }],
      disabled: state.predictionsLocked,
      onSelect: (team) => handleDivisionWinnerChange(conference, division, team),
    });
    field.append(label, control);
    divisionGrid.appendChild(field);
  });
  container.appendChild(divisionGrid);

  if (!divisionWinnersComplete(conference)) return;
  const seedingHeading = document.createElement("div");
  seedingHeading.className = "seed-group-heading seed-order-group";
  seedingHeading.innerHTML =
    "<strong>Rank division winners</strong><span>Drag teams to reorder</span>";
  container.appendChild(seedingHeading);

  const divisionWinnerTeams = new Set(Object.values(state.divisionWinners[conference]).filter(Boolean));
  const winnerGroups = [{ teams: [...divisionWinnerTeams] }];
  const wildCardGroups = DIVISION_ORDER.map((division) => ({
    label: `${conference} ${division}`,
    teams: DIVISION_TEAMS[conference][division].filter(team => !divisionWinnerTeams.has(team)),
  }));
  for (let index = 0; index < 7; index += 1) {
    if (index === 4) {
      const group = document.createElement("div");
      group.className = "seed-group-heading wild-card-group";
      group.innerHTML =
        "<strong>Wild cards</strong><span>Seeds 5–7</span>";
      container.appendChild(group);
    }

    const selectedSeedTeam = state.seeds[conference][index];
    appendSeedRow({
      conference,
      container,
      index,
      selected: selectedSeedTeam,
      groups: index < 4 ? winnerGroups : wildCardGroups,
      disabled: state.predictionsLocked,
      placeholder: index < 4 ? `Select seed ${index + 1}` : "Select a wild-card team",
    });
  }
}

let openTeamCombobox = null;

function closeTeamCombobox() {
  if (!openTeamCombobox) return;
  const { button, listbox, anchor } = openTeamCombobox;
  button.setAttribute("aria-expanded", "false");
  button.removeAttribute("aria-activedescendant");
  listbox.hidden = true;
  anchor.classList.remove("is-open", "opens-up");
  anchor.closest(".conference-card")?.classList.remove("has-open-seed");
  openTeamCombobox = null;
}

function dismissOutsidePicker(event) {
  if (openTeamCombobox && !openTeamCombobox.anchor.contains(event.target)) {
    closeTeamCombobox();
  }
  const pending = document.querySelector('.seed-combobox[aria-pressed="true"]');
  if (pending && event.target.closest(".seed-combobox[aria-pressed]")?.dataset.conference !== pending.dataset.conference) {
    pending.setAttribute("aria-pressed", "false");
  }
}

document.addEventListener("pointerdown", dismissOutsidePicker);
document.addEventListener("focusin", dismissOutsidePicker);

function createTeamCombobox({
  anchor, button, id, label, placeholder, selected, groups, disabled, onSelect,
}) {
  button.id = `${id}-button`;
  button.disabled = disabled;
  button.setAttribute("role", "combobox");
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  button.setAttribute("aria-label", `${label}: ${selected || placeholder}`);

  const listbox = document.createElement("div");
  listbox.className = "seed-listbox";
  listbox.id = `${id}-options`;
  listbox.setAttribute("role", "listbox");
  listbox.setAttribute("aria-label", `${label} teams, ordered by projected wins`);
  listbox.hidden = true;
  button.setAttribute("aria-controls", listbox.id);
  anchor.append(listbox);

  const options = [];
  let renderedTotals;
  function appendGroup(group) {
    if (!group.teams.length) return;
    let parent = listbox;
    if (group.label) {
      parent = document.createElement("div");
      parent.className = "seed-option-group";
      parent.setAttribute("role", "group");
      parent.setAttribute("aria-label", group.label);
      const heading = document.createElement("div");
      heading.className = "seed-option-group-label";
      heading.setAttribute("aria-hidden", "true");
      heading.textContent = group.label;
      parent.append(heading);
      listbox.append(parent);
    }

    sortTeamsByProjection(group.teams).forEach((team) => {
      const option = document.createElement("div");
      const optionIndex = options.length;
      const wins = projectedWins(team).toFixed(1);
      option.className = "seed-option";
      option.id = `${listbox.id}-option-${optionIndex}`;
      option.dataset.team = team;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", String(team === selected));
      option.setAttribute("aria-label", [team, `${wins} projected wins`].filter(Boolean).join(", "));
      const logo = createTeamLogo(team, "seed-option-logo");
      logo.alt = "";
      logo.setAttribute("aria-hidden", "true");
      const teamName = document.createElement("span");
      teamName.className = "seed-option-name";
      teamName.textContent = team;
      const winTotal = document.createElement("span");
      winTotal.className = "seed-option-wins";
      winTotal.textContent = wins;
      option.append(logo, teamName, winTotal);
      parent.append(option);
      options.push(option);
      option.addEventListener("pointermove", (event) => {
        if (event.pointerType === "mouse" && openTeamCombobox?.button === button) {
          setActiveOption(optionIndex);
        }
      });
      option.addEventListener("click", () => {
        chooseTeam(team);
      });
    });
  }

  let activeIndex = -1;

  function setActiveOption(nextIndex) {
    if (activeIndex >= 0) options[activeIndex].classList.remove("is-active");
    activeIndex = nextIndex;
    const active = options[activeIndex];
    active.classList.add("is-active");
    button.setAttribute("aria-activedescendant", active.id);
    active.scrollIntoView({ block: "nearest" });
  }

  function moveActive(direction) {
    setActiveOption((activeIndex + direction + options.length) % options.length);
  }

  function openListbox(direction = 0) {
    if (button.disabled) return;
    // Build only the menu in use. Live totals can arrive while a menu is open.
    if (renderedTotals !== state.winTotals) {
      options.length = 0;
      listbox.replaceChildren();
      activeIndex = -1;
      groups.forEach(appendGroup);
      renderedTotals = state.winTotals;
    }
    if (!options.length) return;
    closeTeamCombobox();
    listbox.hidden = false;
    anchor.classList.add("is-open");
    anchor.closest(".conference-card")?.classList.add("has-open-seed");
    const { top, bottom } = anchor.getBoundingClientRect();
    const above = top - elements.editorTools.offsetHeight;
    const below = pickerViewportBottom() - bottom;
    if (below < 300 && above > below) anchor.classList.add("opens-up");
    const space = anchor.classList.contains("opens-up") ? above : below;
    listbox.style.maxHeight = `${Math.max(120, Math.min(360, space - 16))}px`;
    button.setAttribute("aria-expanded", "true");
    openTeamCombobox = { button, listbox, anchor };
    const selectedIndex = options.findIndex((option) => option.dataset.team === selected);
    const initial = selectedIndex >= 0 ? options[selectedIndex] : direction < 0 ? options.at(-1) : options[0];
    setActiveOption(options.indexOf(initial));
    if (direction && selectedIndex >= 0) moveActive(direction);
  }

  function chooseTeam(team) {
    closeTeamCombobox();
    if (team === selected) return;
    onSelect(team);
    document.getElementById(button.id)?.focus();
  }

  button.addEventListener("click", () => {
    if (openTeamCombobox?.button === button) closeTeamCombobox();
    else openListbox();
  });
  button.addEventListener("keydown", (event) => {
    const isOpen = openTeamCombobox?.button === button;
    if (event.key === "Escape" && isOpen) {
      event.preventDefault();
      closeTeamCombobox();
    } else if (event.key === "Tab" && isOpen) {
      closeTeamCombobox();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (isOpen) moveActive(event.key === "ArrowDown" ? 1 : -1);
      else openListbox(event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Home" || event.key === "End") {
      if (!isOpen) return;
      event.preventDefault();
      setActiveOption(event.key === "Home" ? 0 : options.length - 1);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (isOpen) chooseTeam(options[activeIndex].dataset.team);
      else openListbox();
    }
  });
}

function pickerViewportBottom() {
  const nav = document.querySelector(".primary-nav");
  return nav && getComputedStyle(nav).position === "fixed" ? nav.getBoundingClientRect().top : window.innerHeight;
}

let cancelSeedDrag = null;

function enableSeedDrag(button, conference, index, selected) {
  const handle = document.createElement("span");
  handle.className = "seed-drag-handle";
  handle.title = "Drag to swap seeds";
  handle.setAttribute("aria-hidden", "true");
  button.append(handle);

  button.setAttribute("aria-keyshortcuts", "Alt+ArrowUp Alt+ArrowDown");
  button.addEventListener("keydown", event => {
    if (!event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const to = index + (event.key === "ArrowUp" ? -1 : 1);
    const move = seedDropAction(conference, index, to);
    if (!move) return;
    move();
    document.getElementById(`seed-${conference.toLowerCase()}-${to}-button`)?.focus();
  });

  // Touch scrolling works everywhere except the grip.
  let suppressClick = false;
  button.addEventListener("click", event => {
    if (suppressClick && event.detail) event.stopImmediatePropagation();
    suppressClick = false;
  }, true);
  button.addEventListener("pointerdown", start => {
    if (!start.isPrimary || start.button !== 0 || state.predictionsLocked || cancelSeedDrag) return;
    suppressClick = false;
    if (start.pointerType !== "mouse" && start.target !== handle) return;
    const source = button.closest(".seed-row");
    const list = source.closest(".seed-list");
    const targets = new Map();
    const viewportBottom = pickerViewportBottom();
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    let preview, hint, target, frame, x, y;

    function dropTarget(clientX, clientY) {
      const row = document.elementFromPoint(clientX, clientY)?.closest(".seed-row");
      return targets.has(row) ? row : null;
    }

    function draw() {
      frame = null;
      const top = elements.editorTools.offsetHeight + 48;
      const bottom = viewportBottom - 48;
      const bounds = list.getBoundingClientRect();
      const scroll = y < top && bounds.top < top ? -10 : y > bottom && bounds.bottom > bottom ? 10 : 0;
      if (scroll) {
        window.scrollBy({ top: scroll, behavior: "instant" });
        frame = requestAnimationFrame(draw);
      }
      const next = dropTarget(x, y);
      if (next !== target) {
        target?.classList.remove("seed-drop-target");
        target = next;
        target?.classList.add("seed-drop-target");
        hint.textContent = targets.get(target)?.label || "Drag to a highlighted seed";
      }
      const left = Math.max(8, Math.min(x - 36, window.innerWidth - preview.offsetWidth - 8));
      preview.style.transform = `translate(${left}px, ${Math.max(4, y - 76)}px)`;
    }

    function move(event) {
      if (event.pointerId !== start.pointerId) return;
      x = event.clientX;
      y = event.clientY;
      if (!preview) {
        if (Math.hypot(x - start.clientX, y - start.clientY) < 6) return;
        suppressClick = true;
        closeTeamCombobox();
        list.querySelectorAll(".seed-combobox:enabled").forEach(control => {
          const to = Number(control.dataset.seedIndex);
          const action = seedDropAction(conference, index, to);
          if (!action) return;
          const row = control.closest(".seed-row");
          const label = state.seeds[conference][to] ? `Swap with #${to + 1}` : `Move to #${to + 1}`;
          targets.set(row, { action, id: control.id, label });
          row.classList.add("seed-drop-allowed");
        });
        source.classList.add("seed-drag-source");
        preview = document.createElement("div");
        preview.className = "seed-drag-preview";
        preview.setAttribute("aria-hidden", "true");
        const caption = document.createElement("span");
        hint = document.createElement("small");
        caption.append(getTeamNickname(selected), hint);
        preview.append(createTeamLogo(selected, "seed-drag-logo"), caption);
        document.body.append(preview);
      }
      if (!frame) frame = requestAnimationFrame(draw);
    }

    function cancel() {
      listeners.abort();
      cancelSeedDrag = null;
      if (frame) cancelAnimationFrame(frame);
      preview?.remove();
      source.classList.remove("seed-drag-source");
      targets.forEach((_, row) => row.classList.remove("seed-drop-allowed", "seed-drop-target"));
      if (button.hasPointerCapture(start.pointerId)) button.releasePointerCapture(start.pointerId);
    }

    button.setPointerCapture(start.pointerId);
    cancelSeedDrag = cancel;
    button.addEventListener("pointermove", move, options);
    button.addEventListener("pointerup", event => {
      if (event.pointerId !== start.pointerId) return;
      const drop = preview && targets.get(dropTarget(event.clientX, event.clientY));
      cancel();
      if (!drop || !button.isConnected || state.predictionsLocked) return;
      drop.action();
      document.getElementById(drop.id)?.focus({ preventScroll: true });
    }, options);
    button.addEventListener("lostpointercapture", cancel, options);
    button.addEventListener("pointercancel", cancel, options);
    window.addEventListener("blur", cancel, options);
    window.addEventListener("keydown", event => {
      if (event.key === "Escape") cancel();
    }, options);
  });
}

function appendSeedRow({ conference, container, index, selected, groups, disabled, placeholder }) {
  const row = document.createElement("div");
  row.className = "seed-row";
  if (!IS_NBA && index >= 4) row.classList.add("wild-card-seed");
  row.classList.toggle("locked", disabled);
  const number = document.createElement("span");
  number.className = "seed-number";
  number.textContent = index + 1;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "seed-combobox";
  button.dataset.conference = conference;
  button.dataset.seedIndex = index;
  row.append(number);
  completeSeedRow(row, selected, button, placeholder);
  if (selected && !disabled) enableSeedDrag(button, conference, index, selected);
  const available = groups.map(group => ({
    ...group, teams: group.teams.filter(team => !state.seeds[conference].includes(team)),
  }));
  const remaining = available.flatMap(group => group.teams);
  if (!selected && !disabled && remaining.length === 1) {
    const [team] = remaining;
    row.classList.add("seed-confirm");
    row.querySelector(".seed-team-name").textContent = `Pick ${team}`;
    row.querySelector(".seed-logo-slot").append(createTeamLogo(team, "seed-team-logo"));
    row.querySelector(".seed-chevron").remove();
    button.id = `seed-${conference.toLowerCase()}-${index}-button`;
    button.setAttribute("aria-label", `Pick ${team} for ${conference} seed ${index + 1}`);
    button.addEventListener("click", () => {
      handleSeedChange(conference, index, team);
      document.getElementById(button.id)?.focus();
    });
    container.append(row);
    return;
  }
  if (selected && !available.some(group => group.teams.length)) {
    // Fully ranked NFL winners have no replacements. Allow two taps to swap.
    row.querySelector(".seed-chevron").remove();
    button.id = `seed-${conference.toLowerCase()}-${index}-button`;
    button.disabled = disabled;
    button.setAttribute("aria-label", `${conference} seed ${index + 1}: ${selected}. Select two seeds to swap`);
    button.setAttribute("aria-pressed", "false");
    const pending = () => container.querySelector('.seed-combobox[aria-pressed="true"]');
    button.addEventListener("keydown", event => {
      if (event.key === "Escape") pending()?.setAttribute("aria-pressed", "false");
    });
    button.addEventListener("click", () => {
      const first = pending();
      if (!first) {
        button.setAttribute("aria-pressed", "true");
        showToast("Select another division winner to swap, or tap again to cancel.");
      } else if (first === button) {
        button.setAttribute("aria-pressed", "false");
      } else {
        seedDropAction(conference, Number(first.dataset.seedIndex), index)?.();
        document.getElementById(button.id)?.focus();
      }
    });
    container.append(row);
    return;
  }
  createTeamCombobox({
    anchor: row,
    button,
    id: `seed-${conference.toLowerCase()}-${index}`,
    label: `${conference} seed ${index + 1}`,
    placeholder,
    selected,
    groups: available,
    disabled,
    onSelect: (team) => handleSeedChange(conference, index, team),
  });
  container.append(row);
}

function renderNbaSeeds(conference, container) {
  closeTeamCombobox();
  container.replaceChildren();
  state.seeds[conference].forEach((selected, index) => {
    appendSeedRow({
      conference,
      container,
      index,
      selected,
      groups: [{ teams: TEAMS[conference] }],
      disabled: state.predictionsLocked,
      placeholder: `Select seed ${index + 1}`,
    });
  });
}
