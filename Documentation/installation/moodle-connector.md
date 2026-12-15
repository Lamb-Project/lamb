# Optional Moodle connector in LAMB 0.9

The connector is disabled by default. Before enabling it, generate a dedicated
Fernet key in the backend Python environment.

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set `LAMB_MOODLE_ENCRYPTION_KEY` in the environment file used by Compose
(`.env.next.example` includes the setting), or in the backend environment for a
non-container installation. Recreate the LAMB container after changing its
environment. Keep the key stable and back it up separately from the database.
Changing or losing it makes existing stored Moodle tokens unreadable. Affected
creators must reconnect. There is no plaintext or application-signing-key fallback.

## Set up the school

1. Enable the standard mobile service in Moodle. For QR sign-in, enable
   automatic login by QR. A site-address QR alone cannot sign someone in.
2. In LAMB organization administration, enable the Moodle connector and enter
   the exact HTTPS site URL, including any custom port and installation path.
   It must match Moodle's public `wwwroot`. The instructor's browser, local
   command and LAMB backend must all trust the certificate chain. For a private
   CA, install its public root in each client's trust store. Keep certificate
   verification enabled.
3. Start in read-only mode. Forum posting needs full mode and the forum write
   group. Saving grades needs a separate flag. LEGATUS asks for approval before
   either write. Confirm the organization's model provider is approved for the
   information in student names, posts, grades and submission contents.
   Moodle's own permissions apply to each instructor.

## Connect a Creator account

If you already have your own Moodle mobile-service token, go to **Moodle**,
paste it in **Mobile-service token** and choose **Connect Moodle**. Otherwise
use your profile's login QR.

1. In Moodle, open your profile and display a new automatic-login QR. Take a
   screenshot that shows the complete code and its border. Use one code per
   PNG, JPEG or WebP file, up to 5 MiB and 12 megapixels.
2. In LAMB, choose the image, select your computer's operating system and
   click **Prepare local command**. LAMB checks the school and decodes the
   image in memory. It does not save it as a document or send it to a model.
3. Check that the command names your approved Moodle site. Run it immediately
   on the computer and network that generated the QR. The school sets the
   lifetime. If it expires, has already been used or the network changes,
   generate a fresh code. See [Moodle app security](https://docs.moodle.org/405/en/Moodle_app_security).
4. When your terminal confirms the copy, paste the token in LAMB and click
   **Connect Moodle**. Check the displayed account, site and course list.
   LAMB verifies the identity before storing an encrypted token.
5. The screenshot, command and clipboard all contain private login information.
   Remove your copy of the screenshot, clear the command from terminal history
   and replace the clipboard contents. Keep credentials out of chats and tickets.

macOS needs Terminal, curl and Python 3. Linux also needs a desktop clipboard
tool such as wl-clipboard, xclip or xsel. On Windows use PowerShell with curl.exe
and Set-Clipboard. A small screen can show the form while you use an existing
mobile-service token.

If the save or disconnect confirmation is interrupted, choose **Check saved
account**. This only reads the current state. **Try again** on the course list
reloads it without reconnecting. **Disconnect Moodle** removes LAMB's stored
credential. It does not revoke a token at the school.
