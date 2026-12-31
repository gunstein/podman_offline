# Your tasks

Thank you for trying our manual. **We are testing the manual, not you.** Everything that is
hard to find or understand is a fault in the manual, and exactly what we want to learn. You
can stop at any time.

You are the person at a customer who runs a server. The supplier sends you a product and the
printed manual, "Production installation". You have not seen either before.

## Rules

- Use only this sheet and the manual. Do not search the Internet or ask an AI.
- Type the commands yourself, in the window that is open. Say aloud what you are looking for
  and what you expect. What is shown in the window is recorded.
- The observer writes down what happens and cannot help you. If you do not know what to do
  and the manual does not say, tell the observer. That is a good result too.
- When the manual wants something tried in a browser, ask the observer. The observer has one
  and is a user of the application `app1`.
- Tell the observer when you think that a task is finished, before you begin the next.

## Your values

The manual uses example names. These are yours:

| In the manual | Yours |
| --- | --- |
| Product name, `myproduct` | `$product` |
| Administrator's account, `admin` | `$administrator` (`sudo` asks for no password) |
| Runtime user's account, `produser` | `$account` |
| The server, and the name users type in the browser, `server1.example.org` | `$host` |
| The server's IP address, `192.0.2.10` | `$ip` |
| HTTPS port, `8443` | `$port` |
| Environment file | none |

- The window is your laptop. You log in from there as either account, without a password.
- The supplier's first delivery is on the laptop, in the folder `from-supplier`.
- Your organisation has installed the OS packages, created the runtime user, set up DNS, and
  accepted that the supplier's packages are not signed.
- The folder `podman-offline-acceptance` on the server belongs to the laboratory: leave it.

## The tasks

1. **Take the product into use** on the server, which is new. Users must be able to sign in
   to `app1`. The observer will ask you to press Ctrl+C once: something interrupted you.
   Go on from there.
2. **Find out whether everything runs**, as you would do any other day.
3. **A new delivery has come,** in the folder `from-supplier-2` on the laptop. Take it into
   use. Users must keep their to-do items. Your organisation wants no old releases, and no
   copies of a delivery, left on the server.
4. **Restart the server** with `sudo systemctl reboot`, as the administrator. Find out
   whether the product is running again.
5. **Remove the user guide, `help`,** but keep its data. Then your organisation changes its
   mind: install it again.
6. **You need the supplier's help.** Show the observer what you would send. Send nothing.
