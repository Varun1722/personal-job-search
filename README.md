# Job Finder

Looking for a job means checking dozens of sites, finding out who to write to, and remembering who still owes you an answer. Job Finder does that work, and you make the decisions. It runs on your own laptop, is free, and needs no account.

- **Finds jobs** on LinkedIn, Indeed, Naukri, startup and remote boards, the job boards of investors, and the career pages of hundreds of companies. It also reads the job alerts in your Gmail. You see only what fits your roles, countries, experience and lowest pay.
- **Keeps track** of every application in one list: its stage, the next step, and what needs you today.
- **Writes to people.** It finds someone in HR, a founder or the CTO, writes the email from your own facts, shows who answered, and tells you when to follow up.
- **Works with recruiters.** It keeps the ones you know in one place, with the jobs they sent and a reminder every month, and names agencies you can join in India. It also shows which way gets you interviews.
- **Shows startups that just raised money,** because many of them hire next, sometimes before there is an ad.
- **Finds researchers** on a topic through their papers, and helps you write to them.

It never applies for you or signs in to a job site, and no email goes out until you press Send or Schedule.

## Start it

Paste one line. You do not need to install anything first. If Linux says that curl is missing, run `sudo apt install curl`.

**Mac or Linux**, in Terminal:

```sh
curl -fsSL https://github.com/Varun1722/personal-job-search/archive/main.tar.gz | tar -xzO personal-job-search-main/deploy/install.sh | sh
```

**Windows**, in PowerShell or Command Prompt:

```powershell
powershell -ExecutionPolicy ByPass -c "cmd /c 'curl -fsSL https://github.com/Varun1722/personal-job-search/archive/main.tar.gz | tar -xzO personal-job-search-main/deploy/install.ps1' | Out-String | iex"
```

The first time takes a minute or two and about 1 GB of disk space. Then the page opens in your browser, at http://127.0.0.1:8770. Keep the terminal open while you use it.

- **To open it again, or update it,** paste the same line. Your data stays.
- **To remove it,** delete the folder `personal-job-search` in your home folder. Your data is in there too.
- **To change the code,** clone this repository and run `./start.sh`. On Windows, run `pip install uv` and then `uv run app.py`.

## Use it

1. **You:** add your resume and a few facts. Every email is built from them.
2. **Settings:** connect an AI and Gmail. Both are optional.
3. **Find:** choose roles, countries, experience and pay, and press **Find jobs**. It takes a few minutes, because it reads each site slowly on purpose. You can also look through startups that just raised money, or type a research topic to find people.
4. **Pipeline:** open the entry on top. Check who the email goes to and what it says, then send or schedule it. Change the stage when something happens. Follow-ups show up here by themselves.
5. **Recruiters:** add the recruiters you know, and join a few agencies. When a job comes through one of them, say so when you add it.

Some sites, like Instahyre, Cutshort and Wellfound, do not let programs read them. Set up a job alert there by email, and the search picks up the jobs from your Gmail. LinkedIn and Indeed alerts are known to work. The others are read by the same rules, and the search says so when it could not read any.

## On several computers

Your data is saved on the computer you work on, and never on GitHub. So a second computer starts with an empty list. To have one list everywhere, connect your own Notion. Its free plan is enough.

1. On the computer that has your list, open **Settings**, **Notion**, **One list everywhere**. Paste a [Notion token](https://www.notion.so/developers/tokens). Job Finder makes a private table in your Notion and copies your list into it.
2. Do the same on the other computer, with the same Notion. Your list, your facts and your search settings come over. Add your resume and connect Gmail there again: these stay on each computer.

After that, a change on one computer is on the other within a minute. You can also work offline, and it catches up later. If you changed the same thing on both, the later change counts.

- **On your phone,** open the table in Notion. You can change the stage and the notes there.
- **Scheduled emails** go out from the computer on which you scheduled them.
- **To clean up,** use the stage “Not interested”. If you delete a row in Notion that you already worked on, it comes back.

## Keys and subscriptions

**You need none** to find jobs and researchers, keep track, and get a plain draft of each email. Everything else is optional, and you connect it in Settings:

| To get | You need | It costs |
|---|---|---|
| An AI that finds the right person and writes the email | **One** of these: [Claude Code](https://code.claude.com/docs/en/setup) with a paid Claude plan, [Codex CLI](https://developers.openai.com/codex/cli) with ChatGPT Plus or higher, or an API key from [OpenAI](https://platform.openai.com/api-keys) or [Claude](https://platform.claude.com/settings/keys) | Nothing extra with a plan, but it uses up some of its limit. With a key, a cent or two for an email and roughly 10 to 50 cents to find someone |
| An AI that only writes the email | [Antigravity CLI](https://antigravity.google/docs/cli/overview) or a [Gemini API key](https://aistudio.google.com/api-keys) | Both have a free plan |
| Sending, answers, new recruiters and job alerts on the page | A personal Gmail account with an [app password](https://support.google.com/accounts/answer/185833) | Free |
| Many more people's own addresses | A key for [Email Finder Verifier](https://emailfinderverifier.com) | Free while in beta |
| LinkedIn jobs | Chrome or Edge on your laptop, no login | Free |
| Even more jobs | A key for [SerpApi](https://serpapi.com/users/sign_up) (Google Jobs), [Exa](https://dashboard.exa.ai/api-keys) or [Adzuna](https://developer.adzuna.com/signup) | Each has a free allowance |
| One list on all your computers, or a tracker that you already have in Notion | A [Notion token](https://www.notion.so/developers/tokens) | Free |

Claude Code, Codex and Antigravity are found by themselves once they are installed and you are signed in.

## In your AI app

Gemini, ChatGPT, Claude and Muse can also run it on their own cloud computer, from your phone and with your laptop off. They find jobs and researchers. The pipeline and sending stay on your laptop. Paste:

> Get https://github.com/Varun1722/personal-job-search on your own computer and follow its AGENTS.md. Ask me what jobs I want and find them. Then do this every day at 8:00 AM and send me only the new ones.

That computer must be allowed to use the internet:

- **Gemini:** in Settings, Task settings, turn on **Network access for remote computer**. Then choose **Task** and paste. An exact time needs Google AI Pro or Ultra.
- **ChatGPT:** choose **Work**, then paste.
- **Claude:** [fork this repository](https://github.com/Varun1722/personal-job-search/fork). At [claude.ai/code/routines](https://claude.ai/code/routines), create a task with your fork and **Full** network access, then paste.
- **Muse**, in the US and Canada: just paste.

LinkedIn is skipped there, because it needs Chrome or Edge. Never put keys on such a computer: finding jobs works without them.

## Structure

A small Python program serves a page that only your laptop can open. There is no database: your data is plain files.

```
deploy/          installs, updates and opens it with one command
start.sh         opens it from a clone, or runs one command
app.py           serves the page, and has the commands that AI tools use
finder.py        searches the job sites, with countries.py, boards.mjs and vendor/
researchers.py   finds people through their papers
pipeline.py      your applications and recruiters, their stages and next steps
outreach.py      finds who to write to and writes the email, with your AI
mail.py          sends with Gmail, sees who wrote to you, and reads job alerts
notion.py        talks to Notion, and fills a tracker you already have there
sync.py          keeps your list the same on all your computers, through Notion
store.py         saves everything in data/
web/             the page
data/            yours: keys, resume, pipeline and results. Never on GitHub
AGENTS.md        instructions for AI tools
test_finder.py   the tests: uv run test_finder.py
```

## What stays private

Everything is saved in `data/` on your laptop, and git ignores that folder. Keys and the Gmail app password are saved there as plain text. Others see only this:

- **Job sites:** your job titles and places. [OpenAlex](https://openalex.org) sees your research topic.
- **The [career-ops catalogue](https://career-ops.org),** only if you turn it on under Find: your job titles and countries.
- **Your AI:** your facts and the job ad when it writes, and nothing about you when it searches. It cannot open your files. With a free Gemini key, [Google may read and use what you send](https://ai.google.dev/gemini-api/terms).
- **[Truelist](https://truelist.io):** the address you want to write to, to check that it exists.
- **Email Finder Verifier,** only with its key: names of people at a company and their addresses, which it [keeps for all its customers](https://emailfinderverifier.com/data-privacy/).
- **Notion,** only if you connect it: your list with its contacts, emails and notes, your facts and your search settings. Your resume file, passwords and keys are not sent there. Nobody else sees the table until you share it.

Your Gmail is read on your laptop and nowhere else. The app looks at who sent each new email and at its subject. It opens only answers, emails from people who write about a job or an interview, and the alerts of job sites. It changes nothing there and marks nothing as read. You can turn off the part about new people in Settings, and the alerts under Find.

## Thanks to

[jobber](https://github.com/fourthgenius/jobber) and [career-ops](https://github.com/career-ops-hq/career-ops), which read most of the job sites ([details](vendor/README.md)), [JobSpy](https://github.com/speedyapply/JobSpy), [Hiring Without Whiteboards](https://github.com/poteto/hiring-without-whiteboards), OpenAlex, arXiv and Europe PMC. Fonts: [Geist](https://github.com/vercel/geist-font) and [Libertinus Serif](https://github.com/alerque/libertinus) ([license](web/fonts/LICENSE.txt)). The code is under the [MIT license](LICENSE).
