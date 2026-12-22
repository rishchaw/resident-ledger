"use strict";
const $=id=>document.getElementById(id);
const words={tenantCare:["Tenant care","Para sa mga tenant"],manager:["Manager","Management"],heading:["Tenant sign in","Mag-sign in sa tenant portal"],intro:["Use your building account to report concerns, track updates and share documents.","Mag-sign in para mag-report ng concern, tingnan ang mga update at mag-share ng dokumento."],username:["Username","Username"],password:["Password","Password"],signIn:["Sign in","Mag-sign in"],footer:["English / Filipino · Updates from management","English / Filipino · Mga update mula sa management"]};
Object.assign(words, {
    accountHelp: ["Need an account? Contact building management.", "Wala pa kayong account? Makipag-ugnayan sa management."],
    showPassword: ["Show password", "Ipakita ang password"],
    forgot: ["Forgot password?", "Nakalimutan ang password?"],
    recoveryHeading: ["Reset your password", "Mag-set ng bagong password"],
    recoveryInstructions: [
        "Contact building management privately to get a recovery code. Enter it within 15 minutes and choose a new password.",
        "Mag-private message sa building management para humingi ng recovery code. Ilagay ito sa loob ng 15 minuto at pumili ng bagong password."
    ],
    recoveryCode: ["Recovery code", "Recovery code"],
    newPassword: ["New password", "Bagong password"],
    confirmPassword: ["Repeat new password", "Ulitin ang bagong password"],
    recoveryPasswordHelp: [
        "Use at least 15 characters. Keep your password private.",
        "Gumamit ng hindi bababa sa 15 character. Huwag i-share ang password mo."
    ],
    resetPassword: ["Save new password", "I-save ang bagong password"],
    backToSignIn: ["Back to sign in", "Bumalik sa sign-in"]
});
const languageKey = "ticketpilot-tenant-language";
let language = "en";
try { if (localStorage.getItem(languageKey) === "fil") language = "fil"; } catch {}
$("loginLanguage").value = language;
function phrase(en,fil){return language==="fil"?fil:en}
function message(value, error = true){const root=$("tenantLoginMessage");root.replaceChildren();if(value){const n=document.createElement("div");n.className=error ? "message error" : "message";n.textContent=value;root.append(n)}}
function translate(){document.documentElement.lang=language==="fil"?"fil":"en";document.querySelectorAll("[data-t]").forEach(n=>{if(words[n.dataset.t])n.textContent=words[n.dataset.t][language==="fil"?1:0]})}
function destination(){const target=new URL("/tenant",location.origin);const p=new URLSearchParams(location.hash.slice(1));const id=p.get("ticket"),key=p.get("key");if(/^apt_[0-9a-f]{32}$/.test(id||"")&&/^[A-Za-z0-9_-]{32,128}$/.test(key||""))target.hash=new URLSearchParams({ticket:id,key}).toString();return target.href}
$("loginLanguage").onchange=()=>{language=$("loginLanguage").value;try { localStorage.setItem(languageKey, language); } catch {}translate();message("")};
function revealPassword(show) {
    $("tenantPassword").type = show ? "text" : "password";
    $("showPassword").setAttribute("aria-pressed", String(show));
}
$("showPassword").onclick = () => revealPassword($("tenantPassword").type === "password");
$("tenantLoginForm").onsubmit=async event=>{event.preventDefault();revealPassword(false);const button=$("tenantSignIn");button.disabled=true;message("");try{const r=await fetch("/api/tenant/login",{method:"POST",headers:{"Content-Type":"application/json","X-TicketPilot-Login":"1"},credentials:"same-origin",cache:"no-store",body:JSON.stringify({username:$("tenantUsername").value.trim(),password:$("tenantPassword").value})});if(!r.ok){if(r.status===429)throw new Error(phrase("Too many sign-in attempts. Please wait and try again.","Masyado nang maraming sign-in attempt. Maghintay muna bago subukan ulit."));if(r.status===401)throw new Error(phrase("The username or password is incorrect.","Hindi tama ang username o password."));throw new Error(phrase("Sign-in is unavailable. Please contact building management if this continues.","Hindi makapag-sign in ngayon. Kung paulit-ulit ito, makipag-ugnayan sa management."))}const result=await r.json();if(!result?.tenant?.id||!result?.tenant?.unit||!result.csrf_token)throw new Error(phrase("Sign-in could not be completed. Please try again.","Hindi makumpleto ang sign-in. Subukan muli."));$("tenantLoginForm").reset();location.replace(destination())}catch(error){$("tenantPassword").value="";message(error instanceof TypeError?phrase("Could not connect. Please check your connection and try again.","Hindi makakonekta. I-check ang internet connection at subukan ulit."):error.message)}finally{button.disabled=false}};
translate();

const recoveryForm = $("tenantRecoveryForm");
const recoverySubmit = $("tenantResetPassword");
const backToSignIn = $("backToSignIn");

function showTenantRecovery(show) {
    recoveryForm.reset();
    revealPassword(false);
    $("tenantPassword").value = "";
    recoveryForm.hidden = !show;
    $("tenantLoginForm").hidden = show;
    $("tenantLoginIntro").hidden = show;
    message("");
}

$("openRecovery").onclick = () => {
    showTenantRecovery(true);
    $("tenantRecoveryCode").focus();
};

backToSignIn.onclick = () => {
    showTenantRecovery(false);
    $("openRecovery").focus();
};

function recoveryError(status) {
    switch (status) {
        case 401:
            return phrase("This code is invalid or expired. Check the code or ask management for a new one.",
                          "Hindi tama o expired na ang code. I-check ito o humingi ng bagong code sa management.");
        case 400:
            return phrase("Choose a different password.", "Pumili ng ibang password.");
        case 422:
            return phrase("Check your code and use 15 to 128 characters for the password.",
                          "I-check ang code at gumamit ng 15 hanggang 128 character para sa password.");
        case 429:
            return phrase("Too many attempts. Wait a few minutes, then try again.",
                          "Masyado nang maraming attempt. Maghintay ng ilang minuto bago subukan ulit.");
        default:
            return phrase("Password recovery is temporarily unavailable. Please try again.",
                          "Hindi available ang password recovery sa ngayon. Subukan ulit mamaya.");
    }
}

recoveryForm.onsubmit = async event => {
    event.preventDefault();
    if (recoverySubmit.disabled) return;
    const passwordField = $("tenantNewPassword");
    const confirmation = $("tenantConfirmPassword");
    const password = passwordField.value;
    const codeField = $("tenantRecoveryCode");
    if (!codeField.value.trim()) {
        message(phrase("Enter the recovery code.", "Ilagay ang recovery code."));
        codeField.focus();
        return;
    }
    if (password !== confirmation.value) {
        message(phrase("The passwords do not match.", "Hindi magkapareho ang mga password."));
        confirmation.focus();
        return;
    }

    recoverySubmit.disabled = true;
    backToSignIn.disabled = true;
    message("");
    try {
        const response = await fetch("/api/tenant/recovery", {
            method: "POST",
            headers: {"Content-Type": "application/json", "X-TicketPilot-Login": "1"},
            credentials: "same-origin",
            cache: "no-store",
            body: JSON.stringify({code: codeField.value.trim(), new_password: password})
        });
        if (!response.ok) throw new Error(recoveryError(response.status));
        const {username} = await response.json();
        if (!username) throw new Error(recoveryError(503));
        showTenantRecovery(false);
        $("tenantUsername").value = username;
        $("tenantPassword").focus();
        message(phrase("Password updated. Sign in with your new password.",
                       "Napalitan na ang password mo. Mag-sign in gamit ang bagong password."), false);
    } catch (error) {
        message(error instanceof TypeError ? phrase("Could not connect. Check your connection and try again.",
                                                   "Hindi makakonekta. I-check ang internet at subukan ulit.")
                                          : error.message);
    } finally {
        recoverySubmit.disabled = false;
        backToSignIn.disabled = false;
    }
};

window.addEventListener("pagehide", () => recoveryForm.reset());
