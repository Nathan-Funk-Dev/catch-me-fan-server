// Replacement for CanvasForLogin.TryLogin. The patcher rewrites TryLogin to call
// RevivalLogin.TryLogin(this).
//
// Changes from the original:
//  - No Steam Web API calls. The original fetched the persona name with the
//    developer's API key; this reads it from the local Steam client instead.
//  - Sends a random key made on first run. The server ties it to the Steam ID, so
//    nobody else can log in as this player. No prompt.
//  - Sends an access code too, for servers that use them. The code is kept in PlayerPrefs. When
//    the server asks for one (revival_code|<message>), the login screen's unused
//    text box is shown as a code prompt.
//
// login|<name>|<steamid>|<version>|<access code>|<key>
using System;
using Steamworks;
using UnityEngine;
using UnityEngine.UI;

namespace CatchMeRevival
{
    public static class RevivalLogin
    {
        const string PrefKey = "revival_access_code";
        const string PlayerKeyPref = "revival_player_key";
        const string ForbiddenNameChars = "&|/\\*?<>:\"\n\r";

        public static void TryLogin(CanvasForLogin canvas)
        {
            if (!Application.isEditor && SteamUtils.GetAppID().ToString() != "421030")
            {
                Globals.MessageBox("anti_piracy", delegate { Globals.PiracyForceQuit(); });
                return;
            }
            var magician = Globals.canvasForMagician;
            if (magician != null)
            {
                magician.HideTricksPanel();
                magician.SetTopPanelVisible(false);
                magician.minimap_bg.SetActive(false);
                magician.portrait_bg.SetActive(false);
                magician.CloseButtomUI();
            }
            Globals.socket.serverReplyActions["revival_code"] = OnCodeRequested;
            Globals.self.name = CleanName(SafePersonaName());
            SendLogin();
        }

        static string SafePersonaName()
        {
            try { return SteamFriends.GetPersonaName(); }
            catch (Exception e) { Debug.LogError(e); return null; }
        }

        public static string CleanName(string name)
        {
            if (string.IsNullOrEmpty(name)) return "Thief";
            var sb = new System.Text.StringBuilder();
            foreach (char c in name)
                if (ForbiddenNameChars.IndexOf(c) < 0 && !char.IsControl(c)) sb.Append(c);
            string s = sb.ToString().Trim();
            if (s.Length > 32) s = s.Substring(0, 32);
            return s.Length == 0 ? "Thief" : s;
        }

        static void SendLogin()
        {
            Globals.socket.OpenWaitingUI(string.Empty);
            string code = PlayerPrefs.GetString(PrefKey, string.Empty);
            Globals.socket.Send("login|" + Globals.self.name + "|" + SteamUser.GetSteamID().ToString()
                                + "|" + Globals.versionString + "|" + code + "|" + PlayerKey());
        }

        static string PlayerKey()
        {
            string key = PlayerPrefs.GetString(PlayerKeyPref, string.Empty);
            if (key.Length != 0) return key;
            var bytes = new byte[16];
            new System.Security.Cryptography.RNGCryptoServiceProvider().GetBytes(bytes);
            key = BitConverter.ToString(bytes).Replace("-", string.Empty);
            PlayerPrefs.SetString(PlayerKeyPref, key);
            PlayerPrefs.Save();
            return key;
        }

        // Server: revival_code|<message to show>
        static void OnCodeRequested(string[] reply)
        {
            Globals.socket.CloseWaitingUI();
            string msg = reply.Length > 0 && reply[0] != string.Empty ? reply[0] : "Enter your access code";
            ShowCodeEntry();
            Globals.MessageBox(msg);
        }

        static void ShowCodeEntry()
        {
            var c = Globals.canvasForLogin;
            if (c == null) return;
            c.LoginUIVisible(true);
            var field = c.EnterName;
            field.text = string.Empty;
            field.characterLimit = 24;
            field.contentType = InputField.ContentType.Standard;
            field.interactable = true;
            c.PlaceHolder.text = "Access code";
            c.PlaceHolder.gameObject.SetActive(true);

            field.onValueChanged.RemoveAllListeners();
            DisablePersistent(field.onValueChanged);
            field.onValueChanged.AddListener(s => c.PlaceHolder.gameObject.SetActive(s.Length == 0));
            field.onEndEdit.RemoveAllListeners();
            DisablePersistent(field.onEndEdit);
            field.onEndEdit.AddListener(s =>
            {
                if (Input.GetKey(KeyCode.Return) || Input.GetKey(KeyCode.KeypadEnter)) SubmitCode();
            });

            var btn = c.DiveInBtn;
            btn.onClick.RemoveAllListeners();
            DisablePersistent(btn.onClick);
            btn.onClick.AddListener(SubmitCode);
            btn.interactable = true;
            field.ActivateInputField();
        }

        static void DisablePersistent(UnityEngine.Events.UnityEventBase ev)
        {
            for (int i = 0; i < ev.GetPersistentEventCount(); i++)
                ev.SetPersistentListenerState(i, UnityEngine.Events.UnityEventCallState.Off);
        }

        static void SubmitCode()
        {
            var c = Globals.canvasForLogin;
            if (c == null) return;
            string code = c.EnterName.text.Trim().ToUpperInvariant().Replace(" ", string.Empty);
            if (code.Length == 0) return;
            PlayerPrefs.SetString(PrefKey, code);
            PlayerPrefs.Save();
            c.LoginUIVisible(false);
            SendLogin();
        }
    }
}
