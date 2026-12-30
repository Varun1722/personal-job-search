# Job Finder

Searches many job sites at once and shows only the jobs that fit your roles, countries, experience and lowest pay. Then it keeps track of every application: who to write to, what you sent, who answered and what to do next. It also finds the people who research a topic, and helps you write to them.

It is free and needs no account. Use it inside the AI app you already have, or as a page on your own computer.

## In your AI app

Paste this into Gemini, ChatGPT, Claude or Muse:

> Get https://github.com/Varun1722/personal-job-search on your own computer and follow its AGENTS.md. Ask me what jobs I want and find them. Then do this every day at 8:00 AM and send me only the new ones.

Or, to find researchers:

> Get https://github.com/Varun1722/personal-job-search on your own computer and follow its AGENTS.md. Find the people who research LLM inference, with their email addresses, and help me write to them.

The AI app runs it on its own computer in the cloud, so your phone and laptop can be off. That computer must be allowed to use the internet:

| App | Do this once |
|---|---|
| Gemini, in the phone app or at [gemini.google.com](https://gemini.google.com) | Open Settings, then Task settings, and turn on **Network access for remote computer**. Then choose **Task** next to the text box and paste. |
| ChatGPT | Choose **Work**, then paste. |
| Claude | [Fork this repository](https://github.com/Varun1722/personal-job-search/fork). At [claude.ai/code/routines](https://claude.ai/code/routines), create a task with your fork and an environment whose network access is **Full**, then paste. |
| Muse | Nothing. Paste into a chat. |
| Claude Code, Codex, Antigravity, Cursor, Copilot and others | Clone this repository, open the folder and ask. If your tool does not read AGENTS.md by itself, start with "Follow AGENTS.md". |

Gemini tasks need a personal Google account. An exact time needs Google AI Pro or Ultra; without it you can choose overnight, daytime or evening. Google is still adding the network switch to accounts, and tasks are not available in the EEA, the UK, Switzerland and Nigeria. Muse is only available in the US and Canada.

## On your own computer

You need [git](https://git-scm.com/downloads) and [Python](https://www.python.org/downloads/).

```
git clone https://github.com/Varun1722/personal-job-search
cd personal-job-search
./start.sh
```

On Windows, use `pip install uv` and then `uv run app.py` in place of the last line.

A page opens in your browser. It has four parts:

- **Pipeline** is the main one. Every job, company and researcher is in one list, with its stage, the contact, how well it fits and the next step. What needs you today is on top. Open an entry to write, send or schedule an email, follow up, or note what happened.
- **Find** searches the job sites, or finds [researchers](#writing-to-researchers). The jobs go into your pipeline by themselves, and so does every researcher you choose to write to. A job search takes a few minutes, because it reads each site slowly on purpose. This page also writes the 8 a.m. prompt above for you, from your own search.
- **You** holds the facts that every email is built on. Start here.
- **Settings** connects Gmail and Notion, and sets how many new emails you want to send in a day. All of it is optional.

Do you already have a list of applications in Notion? Connect it in Settings and press "Bring it in".

### Writing to companies

- If Claude Code or Codex is installed on your computer and you are signed in, it finds out who to write to and writes the email. That uses the plan you already have. Antigravity can write too, but not search.
- An API key works as well. Enter one from [OpenAI](https://platform.openai.com/api-keys), [Claude](https://platform.claude.com/settings/keys) or [Gemini](https://aistudio.google.com/api-keys) in Settings. OpenAI and Claude do everything above, and you pay them for what you use: a cent or two for an email, and roughly 10 to 50 cents for finding someone at a company, because the AI reads many pages. You can set a monthly limit where you get the key. Gemini only writes, because Google's terms do not let a program collect what its search finds.
- With no AI you get a plain draft from your own facts, and a prompt to paste into the AI app you use.
- The AI looks for someone in HR, a founder or the CTO, and for that person's own address. An inbox like contact@ is the last resort. It goes through the company's privacy policy and team pages, hiring posts, press releases, research papers and the company register, and takes one or two minutes for each company.
- The entry says where an address is printed. When no page prints it, the app builds it like the company's other addresses and has the mailbox checked before you write. Some mail servers accept every name. Then the app cannot confirm the address, and the entry says so. A link there copies it and opens [Allegrow](https://www.allegrow.co/email-verifier), which can often tell and is free for 100 addresses a day. It only lets people in, so you paste the address there yourself. It is the same when the app's own free checks for the day are used up. If a company prints no address at all, the app tries the usual forms, such as the first name. One that it cannot confirm stays a guess: you can choose it, but the app never does.
- **With a key for [Email Finder Verifier](https://emailfinderverifier.com), the app finds many more people's own addresses.** The key is free while that service is in beta. Enter it in Settings. The app then looks up everybody it finds at a company, even if no page prints an address there, and it can confirm most addresses on servers that accept every name. If an address shows no last name, it could be someone else's with the same first name, and the entry says so.
- Click the name in an email to write to someone else at the same company.
- **Nothing is sent until you press Send or Schedule.** Without Gmail connected, your email opens in Gmail and you send it there.
- With Gmail connected, you send from the page, and answers show up in your pipeline by themselves. This needs a personal Gmail account with 2-Step Verification.
- **Schedule** sends an email later, like in Gmail: tomorrow at 8:00 AM, or at any other time. Gmail does not offer this to other apps, so your computer sends it. It must be on then, with Job Finder running. If it was off, the email goes out when it is back, at most 4 hours late. After that it waits for you. For a time when your computer is off, the same menu opens the email in Gmail, where you can schedule it.
- A follow-up is ready for you after 4 days, and a last one 8 days later. They stop when someone answers, and so does a follow-up that you scheduled.

### Writing to researchers

- Type a topic, and choose whom you want to reach: PhD students and postdocs, professors and group leads, people at companies, or anyone. Everybody gets a label. It comes from their papers: the first author usually did the work, the last one usually leads the group, and the workplace is the one printed there. So it is a good guess, not a fact.
- You see up to three of their papers on the topic, each with its link, a free PDF if there is one, and the sentence that says what they did. A paper that could be by someone else with the same name is left out.
- Choose someone, and you get the summary of their paper next to the email. Write down what you found interesting in it, and your own ideas or questions. The email is built from these two and ends by asking for a short talk. An AI improves only the wording. If you leave them empty, it takes one point from the summary and asks a question about it, but it never claims that you have ideas you did not write down.
- The address is shown only when they printed it on their own paper and it clearly belongs to them. For everyone else you get a link to look for their page.
- If nobody answers, one reminder is ready after a week. There is no second one.

## Good to know

- LinkedIn is read as a guest, with the Chrome or Edge on your own computer. A cloud computer usually has neither, so it skips LinkedIn. To get those jobs on your phone too, turn on daily job alert emails in LinkedIn, connect your mailbox to your AI app, and add to the prompt: "Also add the jobs from today's LinkedIn job alert emails."
- Some sites refuse cloud computers. The list ends with the names of the sites that could not be read.
- It never signs in to a job site or applies for you.

## What stays private

Your pipeline, facts, resume, keys and results are saved in the `data` folder on the computer that runs it. Git ignores that folder, so it cannot end up on GitHub by accident. `data/backup` keeps a copy of your pipeline for each day of the week.

- The job sites see only your job titles and places, and [OpenAlex](https://openalex.org) sees only your research topic.
- The AI gets your facts and the job ad or the summary of the paper when it writes. When it searches the web, it gets no facts about you. In both cases it cannot open your files.
- With an API key, this goes to the company that the key is from. OpenAI and Anthropic do not train on it unless you allow it. With a free Gemini key, [Google may read and use it](https://ai.google.dev/gemini-api/terms) and asks you not to send personal details that way. With a paid key it does not use it to improve its products.
- [Truelist](https://truelist.io/docs/api) checks whether a mailbox exists. It sees the address you want to write to, and nothing about you. It says that it does not store or sell these addresses. The check sends no email, and 25 a day are free. Allegrow sees an address only when you paste it there.
- [Email Finder Verifier](https://emailfinderverifier.com/data-privacy/) is asked only if you add its key. It gets the names of the people the app looks for, the domain of their company, and the addresses it checks. It sends them nothing. It keeps these addresses in a store that all its customers share, and says that it does not sell them.
- Gmail is connected with an [app password](https://support.google.com/accounts/answer/185833), not your real one. It is saved in `data` as plain text. You can delete it in your Google account at any time.
- The small company logos come from each company's own website.

Do not put keys on an AI app's cloud computer. Searching works without them.

## Thanks to

[jobber](https://github.com/fourthgenius/jobber) and [career-ops](https://github.com/career-ops-hq/career-ops), which read most of the job sites ([details](vendor/README.md)), [JobSpy](https://github.com/speedyapply/JobSpy), [Hiring Without Whiteboards](https://github.com/poteto/hiring-without-whiteboards), OpenAlex, arXiv and Europe PMC. The fonts are [Geist](https://github.com/vercel/geist-font) and [Libertinus Serif](https://github.com/alerque/libertinus) ([license](web/fonts/LICENSE.txt)).
