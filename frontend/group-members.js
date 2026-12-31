// Membership list, member removal, commissioner transfer and leaving a group.

let leaveGroupPending = false;
let leaveGroupId = "";
let groupTransferPending = false;

function renderGroupMembers() {
  const list = document.querySelector("#group-member-list");
  if (!list) return;
  list.replaceChildren();
  const group = state.groups.find(item => item.groupId === state.activeGroupId);
  if (!(group?.isCommissioner ?? group?.isCreator)) {
    document.querySelector("#group-member-count").textContent = "";
    return;
  }
  const members = state.groupLeaderboard?.members || [];
  document.querySelector("#group-member-count").textContent = `(${members.length})`;
  document.querySelector("#group-members-status").textContent = "";
  for (const member of members) {
    const item = document.createElement("li");
    item.className = "group-member";
    item.dataset.currentUser = String(Boolean(member.isCurrentUser));
    const identity = document.createElement("div");
    identity.className = "group-member-identity";
    const name = document.createElement("strong");
    name.textContent = member.displayName;
    const badges = document.createElement("div");
    badges.className = "group-member-badges";
    for (const [label, className, visible] of [
      ["Commissioner", "commissioner-badge", member.isCommissioner],
      ["You", "group-you-badge", member.isCurrentUser],
    ]) {
      if (!visible) continue;
      const badge = document.createElement("span");
      badge.className = className;
      badge.textContent = label;
      badges.appendChild(badge);
    }
    const prediction = document.createElement("span");
    prediction.className = "group-member-prediction";
    prediction.textContent = member.hasPrediction ? "Prediction saved" : "No prediction";
    badges.appendChild(prediction);
    identity.append(name, badges);
    item.append(identity);
    if ((group?.isCommissioner ?? group?.isCreator) && !member.isCommissioner && !member.isCurrentUser) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "text-link group-member-remove group-destructive";
      button.textContent = "Remove";
      button.setAttribute("aria-label", `Remove ${member.displayName}`);
      button.addEventListener("click", async () => {
        if (!window.confirm(`Remove ${member.displayName} from ${group.groupName}? They will not be able to rejoin with an invite or password.`)) return;
        button.disabled = true;
        const status = document.querySelector("#group-members-status");
        status.textContent = `Removing ${member.displayName}…`;
        try {
          await apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}/members/${encodeURIComponent(member.userId)}`, { method: "DELETE" });
          await loadGroupLeaderboard(group.groupId);
          status.textContent = `${member.displayName} was removed.`;
        } catch (error) {
          status.textContent = error.message;
          button.disabled = false;
        }
      });
      item.appendChild(button);
    }
    list.appendChild(item);
  }
}

function renderGroupCommissioner() {
  const group = state.groups.find(item => item.groupId === state.activeGroupId);
  const select = document.getElementById("group-new-commissioner");
  const previous = select.value;
  const candidates = (state.groupLeaderboard?.members || []).filter(member => !member.isCurrentUser && !member.isCommissioner);
  select.replaceChildren();
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = candidates.length ? "Choose a member" : "Invite another member to transfer";
  select.appendChild(placeholder);
  for (const member of candidates) {
    const option = document.createElement("option");
    option.value = member.userId;
    option.textContent = member.displayName;
    select.appendChild(option);
  }
  select.value = candidates.some(member => member.userId === previous) ? previous : "";
  select.disabled = groupTransferPending || !(group?.isCommissioner ?? group?.isCreator) || !candidates.length;
  document.getElementById("save-group-commissioner").disabled = select.disabled || !select.value;
}

async function submitGroupCommissioner(event) {
  event.preventDefault();
  const group = state.groups.find(item => item.groupId === state.activeGroupId);
  const replacement = document.getElementById("group-new-commissioner").value;
  if (groupTransferPending || !(group?.isCommissioner ?? group?.isCreator) || !replacement) return;
  const member = state.groupLeaderboard?.members?.find(item => item.userId === replacement && !item.isCurrentUser && !item.isCommissioner);
  if (!member) return;
  const message = document.getElementById("group-commissioner-message");
  groupTransferPending = true;
  renderGroupCommissioner();
  message.textContent = "Transferring…";
  try {
    await apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}/commissioner`, { method: "POST", body: JSON.stringify({ newCommissionerId: replacement }) });
    if (!state.signedIn || state.activeGroupId !== group.groupId) return;
    // Hide privileged controls immediately, even if the subsequent refresh fails.
    group.isCommissioner = false;
    group.isCreator = false;
    if (state.groupLeaderboard?.members) {
      state.groupLeaderboard.members.forEach(item => { item.isCommissioner = item.userId === replacement; });
    }
    renderGroups();
    await refreshGroups(group.groupId);
    if (!state.signedIn || state.activeGroupId !== group.groupId) return;
    document.getElementById("group-settings-trigger").focus();
    showToast(`${member.displayName} is now commissioner. You’re still a member.`);
  } catch (error) {
    if (state.signedIn && state.activeGroupId === group.groupId) message.textContent = error.message;
  } finally {
    groupTransferPending = false;
    renderGroupCommissioner();
  }
}

function resetLeaveGroupDialog() {
  leaveGroupPending = false;
  leaveGroupId = "";
  elements.leaveGroupDescription.textContent = "";
  elements.leaveGroupMessage.textContent = "";
  elements.confirmLeaveGroup.disabled = false;
  elements.confirmLeaveGroup.removeAttribute("aria-busy");
  elements.confirmLeaveGroup.textContent = "Leave group";
}

async function openLeaveGroupDialog(group) {
  if (!group || (group.isCommissioner ?? group.isCreator) || !elements.leaveGroupDialog) return;
  closeGroupSettings();
  resetLeaveGroupDialog();
  leaveGroupId = group.groupId;
  elements.leaveGroupTitle.textContent = `Leave ${group.groupName}?`;
  elements.leaveGroupDescription.textContent = "You can rejoin later with an invite or the group password.";
  elements.leaveGroupDialog.showModal();
  elements.confirmLeaveGroup.focus();
}

async function submitLeaveGroup(event) {
  event.preventDefault();
  const group = state.groups.find(
    (candidate) => candidate.groupId === leaveGroupId,
  );
  if (leaveGroupPending || !group || (group.isCommissioner ?? group.isCreator)) return;

  leaveGroupPending = true;
  elements.confirmLeaveGroup.disabled = true;
  elements.confirmLeaveGroup.setAttribute("aria-busy", "true");
  elements.confirmLeaveGroup.textContent = "Leaving…";
  elements.leaveGroupMessage.textContent = "Leaving the group…";
  try {
    await apiRequest(
      `/api/groups/${encodeURIComponent(group.groupId)}/membership`,
      {
        method: "DELETE",
        body: JSON.stringify({}),
      },
    );
    finishGroupExit(group.groupId, elements.leaveGroupDialog);
    showToast(`You left ${group.groupName}.`);
  } catch (error) {
    elements.leaveGroupMessage.textContent =
      `Could not leave the group: ${error.message}`;
  } finally {
    leaveGroupPending = false;
    elements.confirmLeaveGroup.removeAttribute("aria-busy");
    elements.confirmLeaveGroup.textContent = "Leave group";
    if (elements.leaveGroupDialog.open) {
      elements.confirmLeaveGroup.disabled = false;
    }
  }
}
