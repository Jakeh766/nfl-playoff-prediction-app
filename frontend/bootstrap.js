document.querySelectorAll(".conference-logo").forEach((logo) => {
  logo.addEventListener("error", () => logo.classList.add("logo-error"));
});
elements.buildBracket?.addEventListener("click", buildBracket);
elements.randomizeBracket?.addEventListener("click", randomizeBracket);
elements.savePrediction?.addEventListener("click", savePrediction);
if (PAGE === "picks") initializePredictionActions();
elements.signInForm.addEventListener("submit", submitSignIn);
elements.createAccountForm.addEventListener("submit", submitCreateAccount);
elements.confirmAccountForm.addEventListener("submit", submitConfirmAccount);
elements.forgotPasswordForm.addEventListener("submit", submitForgotPassword);
elements.resetPasswordForm.addEventListener("submit", submitResetPassword);
document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
  toggle.addEventListener("click", () => {
    setPasswordVisibility(toggle, toggle.getAttribute("aria-pressed") !== "true");
  });
});
elements.leaderboardNameForm.addEventListener("submit", submitLeaderboardName);
elements.leaderboardNameInput.addEventListener("invalid", () => {
  explainNameValidation(elements.leaderboardNameInput, 24);
});
elements.leaderboardNameInput.addEventListener("input", () => {
  elements.leaderboardNameInput.setCustomValidity("");
});
elements.groupName?.addEventListener("invalid", () => {
  explainNameValidation(elements.groupName, 40);
});
elements.groupName?.addEventListener("input", () => {
  elements.groupName.setCustomValidity("");
});
initializeGroupsNavigation();
if (typeof initializeGroupsPage === "function") initializeGroupsPage();
elements.classicLeaderboardMode?.addEventListener("click", () => {
  selectLeaderboardScoringMode("classic");
});
elements.upsetLeaderboardMode?.addEventListener("click", () => {
  selectLeaderboardScoringMode("vegas");
});
elements.createGroup?.addEventListener("click", () => openGroupAction("create"));
elements.joinGroup?.addEventListener("click", () => openGroupAction("join"));
elements.homeCreateGroup?.addEventListener("click", () => openGroupAction("create"));
elements.homeJoinGroup?.addEventListener("click", () => openGroupAction("join"));
elements.homeAcceptInvite?.addEventListener("click", acceptPendingGroupInvite);
elements.groupForm?.addEventListener("submit", submitGroup);
elements.cancelGroup?.addEventListener("click", () => elements.groupDialog.close());
elements.groupDialog?.addEventListener("close", () => {
  elements.groupForm.reset();
  resetPasswordVisibility(elements.groupForm);
  elements.groupDialogMessage.textContent = "";
});
if (typeof initializeGroupSettings === "function") initializeGroupSettings();
if (PAGE === "groups") {
  elements.shareGroupInvite?.addEventListener("click", shareActiveGroupInvite);
  elements.editGroupSports?.addEventListener("click", openEditGroupSportsDialog);
  elements.editGroupSportsForm?.addEventListener("submit", submitEditGroupSports);
  elements.cancelEditGroupSports?.addEventListener("click", () => elements.editGroupSportsDialog.close());
  elements.leaveGroup?.addEventListener("click", () => {
    const group = state.groups.find(
      (candidate) => candidate.groupId === state.activeGroupId,
    );
    if (group) openLeaveGroupDialog(group);
});
elements.deleteGroup?.addEventListener("click", () => {
  const group = state.groups.find(
    (candidate) => candidate.groupId === state.activeGroupId,
  );
  if (group) openDeleteGroupDialog(group);
});
}
elements.copyGroupInvite?.addEventListener("click", copyGroupInviteLink);
elements.shareGroupInviteNative?.addEventListener("click", shareGroupInviteNatively);
elements.closeGroupInvite?.addEventListener("click", () => {
  elements.groupInviteDialog.close();
});
elements.groupInviteDialog?.addEventListener("close", () => {
  elements.groupInviteLink.value = "";
  elements.groupInviteMessage.textContent = "";
  elements.copyGroupInvite.textContent = "Copy invite link";
});
if (PAGE === "groups") {
  elements.leaveGroupForm?.addEventListener("submit", submitLeaveGroup);
  elements.cancelLeaveGroup?.addEventListener("click", () => {
    if (!leaveGroupPending) elements.leaveGroupDialog.close();
});
elements.leaveGroupDialog?.addEventListener("cancel", (event) => {
  if (leaveGroupPending) event.preventDefault();
});
elements.leaveGroupDialog?.addEventListener("close", resetLeaveGroupDialog);
elements.deleteGroupForm?.addEventListener("submit", submitDeleteGroup);
elements.deleteGroupConfirmation?.addEventListener(
  "input",
  updateDeleteGroupConfirmation,
);
elements.cancelDeleteGroup?.addEventListener("click", () => {
  if (!deleteGroupPending) elements.deleteGroupDialog.close();
});
elements.deleteGroupDialog?.addEventListener("cancel", (event) => {
  if (deleteGroupPending) event.preventDefault();
});
elements.deleteGroupDialog?.addEventListener("close", resetDeleteGroupDialog);
}
elements.changeLeaderboardName.addEventListener("click", () => {
  closeAccountModal({ restoreFocus: false });
  openLeaderboardNameDialog(false);
});
elements.cancelLeaderboardName.addEventListener("click", closeLeaderboardNameDialog);
elements.leaderboardNameDialog.addEventListener("cancel", () => {
  pendingPredictionSave = false;
});
elements.leaderboardNameDialog.addEventListener("close", () => {
  pendingPredictionSave = false;
  elements.leaderboardNameMessage.textContent = "";
});
elements.forgotPassword.addEventListener("click", (event) => {
  event.preventDefault();
  elements.forgotEmail.value = elements.loginEmail.value.trim();
  showAuthPanel("forgotPassword");
  elements.forgotEmail.focus();
});
elements.createAccount.addEventListener("click", (event) => {
  event.preventDefault();
  elements.createEmail.value = elements.loginEmail.value.trim();
  showAuthPanel("createAccount");
  elements.createEmail.focus();
});
elements.createAccountBack.addEventListener("click", () => showAuthPanel("signIn"));
elements.confirmAccountBack.addEventListener("click", () => {
  pendingAccountCredentials = null;
  showAuthPanel("signIn");
});
elements.forgotPasswordBack.addEventListener("click", () => showAuthPanel("signIn"));
elements.resetPasswordBack.addEventListener("click", () => showAuthPanel("signIn"));
elements.resendConfirmation.addEventListener("click", resendConfirmationCode);
elements.openPrediction.addEventListener("click", () => openPrediction());
elements.closePublicBracket?.addEventListener("click", () => {
  elements.publicBracketDialog.close();
});
elements.publicBracketDialog?.addEventListener("close", () => {
  publicBracketRequest += 1;
  elements.publicBracketStatus.textContent = "";
  elements.publicBracketStatus.title = "";
  elements.publicBracketContent.innerHTML = "";
});
elements.headerAccount.addEventListener("click", () => {
  openAccountModal();
});
elements.closeAccountDialog.addEventListener("click", () => {
  closeAccountModal();
});
elements.accountDialog.addEventListener("close", () => {
  if (!state.signedIn) pendingGroupAction = "";
});
elements.accountSignOut.addEventListener("click", signOut);
elements.deleteAccount.addEventListener("click", () => {
  closeAccountModal({ restoreFocus: false });
  openDeleteAccountDialog();
});
elements.deleteAccountForm.addEventListener("submit", submitDeleteAccount);
elements.deleteAccountConfirmation.addEventListener(
  "input",
  updateDeleteAccountConfirmation,
);
elements.cancelDeleteAccount.addEventListener("click", () => {
  if (!deleteAccountPending) elements.deleteAccountDialog.close();
});
elements.deleteAccountDialog.addEventListener("cancel", (event) => {
  if (deleteAccountPending) event.preventDefault();
});
elements.deleteAccountDialog.addEventListener("close", resetDeleteAccountDialog);
window.addEventListener("pageshow", resetSignInButton);

async function initializeAuthentication() {
  if (!authIsConfigured()) {
    if (LEADERBOARD_PROFILE_PREVIEW) {
      renderAuthentication(true);
      state.userEmail = "preview@example.com";
      elements.accountEmail.textContent = state.userEmail;
      renderLeaderboardProfile();
      openLeaderboardNameDialog(true);
      elements.leaderboardNameMessage.textContent =
        "Preview only — saving is unavailable on the local static server.";
      return;
    }
    renderAuthentication(false);
    elements.signIn.disabled = true;
    elements.authMessage.textContent = LOCAL_PREVIEW
      ? "Authentication and saved predictions are unavailable in the local static preview."
      : "Authentication is not configured for this deployment.";
    return;
  }

  resetSignInButton();

  try {
    const accessToken = await getValidAccessToken();
    renderAuthentication(Boolean(accessToken));
    if (!accessToken) {
      showAuthPanel("signIn");
      return;
    }

    if (PAGE !== "groups") refreshGroupMemberships().catch(() => {});

    await refreshProfile();
    if (PAGE === "picks") {
      await refreshSavedPrediction();
    } else if (PAGE === "groups") {
        await refreshGroups();
      }
    } catch (error) {
      // Expired credentials are cleared by the auth/API layer. Keep them on service outages.
      renderAuthentication(false);
      showAuthPanel("signIn", error.message);
    }
}

if (PAGE === "picks") loadWinTotals();
if (elements.leaderboardBody && window.location.hash !== "#groups") loadLeaderboard();
const deadlineReady = ["home", "picks"].includes(PAGE) ? initializePredictionWindow() : null;
if (typeof renderHomeGroupInvite === "function") renderHomeGroupInvite();
const authenticationReady = initializeAuthentication();
if (PAGE === "picks") Promise.all([deadlineReady, authenticationReady]).then(initializeEditorSession);
if (typeof openPublicPredictionFromUrl === "function") openPublicPredictionFromUrl();
