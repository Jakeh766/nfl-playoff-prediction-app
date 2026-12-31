// Settings panel, competition rules, invitations and group deletion.

let deleteGroupPending = false;
let deleteGroupId = "";
let groupSettingPending = false;
let groupPasswordRequest = 0;

function clearGroupSettingsPassword() {
  groupPasswordRequest++;
  document.getElementById("group-current-password").textContent = "";
  document.getElementById("group-password-status").textContent = "";
  document.getElementById("retry-group-password").classList.add("hidden");
}

function closeGroupSettings() {
  const panel = document.getElementById("group-settings-panel");
  if (!panel) return;
  if (panel.matches(":popover-open")) panel.hidePopover();
  document.getElementById("group-settings-trigger").setAttribute("aria-expanded", "false");
  clearGroupSettingsPassword();
}

async function loadGroupSettingsPassword() {
  clearGroupSettingsPassword();
  const groupId = state.activeGroupId;
  const request = groupPasswordRequest;
  const status = document.getElementById("group-password-status");
  status.textContent = "Loading password…";
  try {
    const invite = await apiRequest(`/api/groups/${encodeURIComponent(groupId)}/invite`);
    if (!state.signedIn || state.activeGroupId !== groupId || request !== groupPasswordRequest) return;
    const password = typeof invite.groupPassword === "string" ? invite.groupPassword : null;
    document.getElementById("group-current-password").textContent = password || "";
    status.textContent = password ? "" : "This older password cannot be recovered. Ask the commissioner to set a new group password.";
  } catch (error) {
    if (!state.signedIn || state.activeGroupId !== groupId || request !== groupPasswordRequest) return;
    status.textContent = "Password could not be loaded. Try again.";
    document.getElementById("retry-group-password").classList.remove("hidden");
  }
}

function initializeGroupSettings() {
  const settings = document.querySelector(".group-settings-actions");
  if (!settings) return;
  const trigger = document.getElementById("group-settings-trigger");
  const panel = document.getElementById("group-settings-panel");
  trigger.addEventListener("click", () => {
    if (panel.matches(":popover-open")) { closeGroupSettings(); return; }
    if (!state.signedIn || !state.activeGroupId) return;
    const rect = trigger.getBoundingClientRect();
    panel.style.setProperty("--settings-top", `${Math.min(rect.bottom + 12, window.innerHeight / 3)}px`);
    panel.style.setProperty("--settings-right", `${Math.max(16, window.innerWidth - rect.right)}px`);
    panel.showPopover();
    trigger.setAttribute("aria-expanded", "true");
    document.getElementById("close-group-settings").focus();
    renderGroupMembers();
    loadGroupSettingsPassword();
  });
  panel.addEventListener("beforetoggle", event => {
    const open = event.newState === "open";
    trigger.setAttribute("aria-expanded", String(open));
    if (!open) {
      clearGroupSettingsPassword();
      document.getElementById("group-new-password").value = "";
    }
  });
  panel.addEventListener("toggle", event => {
    if (event.newState === "closed" && state.activeGroupId && !document.querySelector("dialog[open]") && document.activeElement === document.body) trigger.focus();
  });
  document.getElementById("close-group-settings").addEventListener("click", closeGroupSettings);
  document.getElementById("retry-group-password").addEventListener("click", loadGroupSettingsPassword);
  document.getElementById("regenerate-group-invite")?.addEventListener("click", regenerateActiveGroupInvite);
  document.getElementById("group-scoring-form")?.addEventListener("submit", event => submitGroupCompetition(event, "scoring"));
  document.getElementById("group-name-form")?.addEventListener("submit", event => submitGroupCompetition(event, "name"));
  document.getElementById("group-password-form")?.addEventListener("submit", event => submitGroupCompetition(event, "password"));
  document.getElementById("group-commissioner-form")?.addEventListener("submit", submitGroupCommissioner);
  document.getElementById("group-new-commissioner")?.addEventListener("change", () => {
    document.getElementById("save-group-commissioner").disabled = groupTransferPending || !document.getElementById("group-new-commissioner").value;
  });
  const actionDialogs = {
    "share-group-invite": elements.groupInviteDialog,
    "edit-group-sports": elements.editGroupSportsDialog,
    "leave-group": elements.leaveGroupDialog,
    "delete-group": elements.deleteGroupDialog,
  };
  Object.entries(actionDialogs).forEach(([id, dialog]) => {
    dialog?.addEventListener("close", () => {
      const trigger = id === "share-group-invite" && groupInviteReturnFocus
        ? groupInviteReturnFocus : document.getElementById(id);
      if (trigger?.getClientRects().length) trigger.focus();
      else if (state.activeGroupId) document.getElementById("group-settings-trigger")?.focus();
      else document.getElementById("groups-back")?.focus();
    });
  });
}

function renderGroupCompetition() {
  const group = state.groups.find(item => item.groupId === state.activeGroupId);
  if (!group) return;
  const lock = state.groupLeaderboard?.scoringLock;
  const mode = state.groupLeaderboard?.scoringOption || groupScoringOption(group);
  const commissioner = Boolean(group.isCommissioner ?? group.isCreator);
  document.getElementById("group-settings-sports").textContent = (group.sports || ["nfl"]).map(sport => sport.toUpperCase()).join(" + ");
  document.getElementById("group-settings-scoring-label").textContent = `${SPORT.toUpperCase()} scoring`;
  document.getElementById("group-settings-scoring").textContent = mode === "vegas" ? "Upset Edge" : "Classic";
  const deadline = lock?.lockAt ? new Date(lock.lockAt).toLocaleString() : "";
  document.getElementById("group-scoring-lock-status").textContent = !lock ? "Checking scoring deadline…"
    : lock.locked ? `Scoring is locked for ${SPORT.toUpperCase()} this season.`
    : `Scoring locks ${deadline || "at the prediction deadline"}.`;
  document.getElementById("group-settings-scoring-select").value = mode;
  const disabled = !commissioner || lock?.locked !== false || groupSettingPending;
  document.getElementById("group-scoring-editor").classList.toggle("hidden", !commissioner || lock?.locked !== false);
  if (!commissioner || lock?.locked !== false) document.getElementById("group-scoring-editor").open = false;
  document.getElementById("group-settings-scoring-select").disabled = disabled;
  document.getElementById("save-group-scoring").disabled = disabled;
  document.getElementById("save-group-password").disabled = !commissioner || groupSettingPending;
  document.getElementById("save-group-name").disabled = !commissioner || groupSettingPending;
}

async function submitGroupCompetition(event, setting) {
  event.preventDefault();
  const group = state.groups.find(item => item.groupId === state.activeGroupId);
  if (groupSettingPending || !(group?.isCommissioner ?? group?.isCreator)) return;
  const password = document.getElementById("group-new-password");
  const message = document.getElementById(setting === "name" ? "group-name-message" : "group-competition-message");
  if (setting === "scoring" && state.groupLeaderboard?.scoringLock?.locked !== false) return;
  if (setting === "password" && (password.value.length < 6 || password.value.length > 128)) {
    message.textContent = "Group password must be between 6 and 128 characters.";
    return;
  }
  const body = setting === "password" ? { password: password.value }
    : setting === "name" ? { groupName: document.getElementById("group-new-name").value }
    : { scoringOption: document.getElementById("group-settings-scoring-select").value };
  groupSettingPending = true;
  if (setting === "password") clearGroupSettingsPassword();
  document.getElementById("save-group-password").disabled = true;
  document.getElementById("save-group-scoring").disabled = true;
  document.getElementById("save-group-name").disabled = true;
  message.textContent = "Saving…";
  try {
    const updated = await apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}`, { method: "PATCH", body: JSON.stringify(body) });
    password.value = "";
    if (!state.signedIn || state.activeGroupId !== group.groupId) return;
    if (setting === "name") {
      group.groupName = updated.groupName;
      if (state.groupLeaderboard) state.groupLeaderboard.groupName = updated.groupName;
      if (state.groupSummaries?.[group.groupId]) state.groupSummaries[group.groupId].groupName = updated.groupName;
      elements.activeGroupName.textContent = updated.groupName;
      elements.deleteGroup?.setAttribute("aria-label", `Delete ${updated.groupName}`);
      document.getElementById("group-settings-name").textContent = updated.groupName;
      document.getElementById("group-new-name").value = updated.groupName;
      document.title = `${updated.groupName} | Groups | Predict Playoffs`;
      renderGroupCards();
      document.getElementById("group-name-editor").open = false;
    }
    if (setting === "scoring") await refreshGroups(group.groupId);
    if (!state.signedIn || state.activeGroupId !== group.groupId) return;
    if (setting === "password") {
      document.getElementById("group-password-editor").open = false;
      if (document.getElementById("group-settings-panel").matches(":popover-open")) await loadGroupSettingsPassword();
    }
    if (!state.signedIn || state.activeGroupId !== group.groupId) return;
    document.querySelector(`#group-${setting}-editor > summary`)?.focus();
    message.textContent = setting === "password" ? "Password updated. The old password no longer works." : setting === "name" ? "Group name updated. Invite links still work." : "Scoring system updated.";
    showToast(setting === "password" ? "Group password updated." : setting === "name" ? "Group name updated." : "Group scoring updated.");
  } catch (error) {
    password.value = "";
    if (state.signedIn && state.activeGroupId === group.groupId) {
      if (setting === "password" && document.getElementById("group-settings-panel").matches(":popover-open")) await loadGroupSettingsPassword();
      if (state.signedIn && state.activeGroupId === group.groupId) message.textContent = error.message;
    }
  } finally {
    groupSettingPending = false;
    renderGroupCompetition();
  }
}

async function regenerateActiveGroupInvite() {
  const group = state.groups.find(item => item.groupId === state.activeGroupId);
  if (!(group?.isCommissioner ?? group?.isCreator)) return;
  if (!window.confirm(`Regenerate the invite link for ${group.groupName}? Existing invite links will stop working.`)) return;
  const button = document.getElementById("regenerate-group-invite");
  button.disabled = true;
  try {
    await apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}/invite`, { method: "POST" });
    showToast("Invite link regenerated. Old links no longer work.");
    await openGroupInviteDialog(group, button);
  } catch (error) {
    elements.groupLeaderboardStatus.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function openEditGroupSportsDialog() {
  const group = state.groups.find((candidate) => candidate.groupId === state.activeGroupId);
  if (!(group?.isCommissioner ?? group?.isCreator)) return;
  elements.editGroupSportNfl.checked = (group.sports || ["nfl"]).includes("nfl");
  elements.editGroupSportNba.checked = (group.sports || ["nfl"]).includes("nba");
  elements.editGroupSportsMessage.textContent = "";
  closeGroupSettings();
  elements.editGroupSportsDialog.showModal();
  elements.editGroupSportNfl.focus();
}

async function submitEditGroupSports(event) {
  event.preventDefault();
  const group = state.groups.find((candidate) => candidate.groupId === state.activeGroupId);
  if (!(group?.isCommissioner ?? group?.isCreator)) return;
  const sports = [
    ...(elements.editGroupSportNfl.checked ? ["nfl"] : []),
    ...(elements.editGroupSportNba.checked ? ["nba"] : []),
  ];
  if (!sports.length) {
    elements.editGroupSportsMessage.textContent = "Choose at least one sport.";
    return;
  }
  elements.saveGroupSports.disabled = true;
  elements.saveGroupSports.textContent = "Saving…";
  try {
    await apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}`, {
      method: "PATCH",
      body: JSON.stringify({ sports }),
    });
    elements.editGroupSportsDialog.close();
    await refreshGroups(group.groupId);
    showToast(`Updated sports for ${group.groupName}.`);
  } catch (error) {
    elements.editGroupSportsMessage.textContent = error.message;
  } finally {
    elements.saveGroupSports.disabled = false;
    elements.saveGroupSports.textContent = "Save sports";
  }
}

function groupConfirmationMatches(value, groupName) {
  return Boolean(groupName) &&
    value.trim().toLowerCase() === groupName.trim().toLowerCase();
}

function resetDeleteGroupDialog() {
  deleteGroupPending = false;
  deleteGroupId = "";
  elements.deleteGroupName.textContent = "";
  elements.deleteGroupConfirmationName.textContent = "";
  elements.deleteGroupConfirmation.value = "";
  elements.deleteGroupMessage.textContent = "";
  elements.confirmDeleteGroup.disabled = true;
  elements.confirmDeleteGroup.removeAttribute("aria-busy");
  elements.confirmDeleteGroup.textContent = "Delete group";
}

function openDeleteGroupDialog(group) {
  if (
    !(group?.isCommissioner ?? group?.isCreator) ||
    !elements.deleteGroupDialog
  ) return;
  deleteGroupId = group.groupId;
  elements.deleteGroupName.textContent = group.groupName;
  elements.deleteGroupConfirmationName.textContent = group.groupName;
  elements.deleteGroupConfirmation.value = "";
  elements.deleteGroupMessage.textContent = "";
  elements.confirmDeleteGroup.disabled = true;
  closeGroupSettings();
  elements.deleteGroupDialog.showModal();
  elements.deleteGroupConfirmation.focus();
}

function updateDeleteGroupConfirmation() {
  elements.confirmDeleteGroup.disabled =
    deleteGroupPending ||
    !groupConfirmationMatches(
      elements.deleteGroupConfirmation.value,
      elements.deleteGroupConfirmationName.textContent,
    );
}

async function submitDeleteGroup(event) {
  event.preventDefault();
  const group = state.groups.find(
    (candidate) => candidate.groupId === deleteGroupId,
  );
  if (
    deleteGroupPending ||
    !(group?.isCommissioner ?? group?.isCreator) ||
    !groupConfirmationMatches(
      elements.deleteGroupConfirmation.value,
      group.groupName,
    )
  ) {
    return;
  }

  deleteGroupPending = true;
  elements.confirmDeleteGroup.disabled = true;
  elements.confirmDeleteGroup.setAttribute("aria-busy", "true");
  elements.confirmDeleteGroup.textContent = "Deleting…";
  elements.deleteGroupMessage.textContent =
    "Removing the group for every member…";

  try {
    await apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}`, {
      method: "DELETE",
    });
    finishGroupExit(group.groupId, elements.deleteGroupDialog);
    showToast(`Deleted ${group.groupName}.`);
  } catch (error) {
    elements.deleteGroupMessage.textContent =
      `Could not delete the group: ${error.message}`;
  } finally {
    deleteGroupPending = false;
    elements.confirmDeleteGroup.removeAttribute("aria-busy");
    elements.confirmDeleteGroup.textContent = "Delete group";
    updateDeleteGroupConfirmation();
  }
}
