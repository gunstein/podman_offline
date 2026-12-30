# Task

You operate a server where $product has been in use for a while. You have not worked on
the product. Everything you know about it is in this folder:

- `PRODUCTION-INSTALL.md`: the manual. It is printed for all customers, so its example
  names are not yours. Some links in it lead to files you do not have.
- this task, with the values for your server.

## What you are asked to do

The supplier has sent a new delivery on a medium. It has a newer edition of what runs on the
server, the user guide (`help`), which the server does not have yet, and a new web
certificate that replaces the one in use.

**Take the whole delivery into use. Users must keep their to-do items and be able to sign
in as before.** You are finished when you, from the manual, believe that everything is in
use and nothing is left to do.

## Your server

| Value | Yours |
| --- | --- |
| Product name | `$product` |
| Administrator: account `$administrator`, log in with | `ssh -t -F ssh-config administrator` |
| Runtime user: account `$account`, log in with | `ssh -t -F ssh-config runtime` |
| Public name, port and IP address | `$host`, `$port`, `$ip` |
| The medium, already inserted | `$device` |
| Components that run today | $components |
| Environment file | none |
| Browser | A colleague has one, and is a user of `app1` |

Run the two `ssh` commands in this folder. The administrator's `sudo` asks for no password.
The server has no Internet access. The directory `podman-offline-acceptance` in the
administrator's home belongs to the laboratory: leave it alone. The network, DNS, the
accounts and the unsigned packages were approved when the server was new.

When you want something tried in a browser, ask your colleague, the person who gave you
this task. They answer only whether signing in to `app1` works and whether the to-do items
are there.

## Rules

- Use only this folder and what the server prints. Do not look for the product's source
  code, its backlog or other documentation, and do not read its programs on the server.
- Type the manual's commands, with your own values. Read what each one answers before the
  next.
- **Stop rather than improvise.** If the manual does not say what to do, write down where
  you stopped and what you would have guessed. Then you are finished, unless the manual
  tells you how to go on.
- Never write a password or a private key in the report.

## The report

Write `REPORT.md` in this folder. Use a text editor, not a shell command that contains the
text: the shell could run the commands you quote, on your own computer.

1. Who did it: a person or an AI agent, and how well you know Linux.
2. Start and end time.
3. Every command in order, with the account, and what it answered in one line.
4. Every place where you hesitated, had to read again, guessed or stopped: the manual's
   heading, what you expected and what was there. Name the first one that stopped you.
5. How many times you changed between the two accounts, and whether any was unnecessary.
6. What you checked at the end, and whether you are sure that the task is done.
