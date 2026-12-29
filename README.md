# Job Finder

Searches many job sites at once and shows only the jobs that fit your roles, countries, experience and lowest pay. It also finds the people who research a topic, with their email addresses, and helps you write to them.

It is free and needs no account. Use it inside the AI app you already have, or as a page on your own computer.

## In your AI app

Paste this into Gemini, ChatGPT, Claude or Muse:

> Get https://github.com/Varun1722/personal-job-search on your own computer and follow its AGENTS.md. Ask me what jobs I want and find them. Then do this every day at 8:00 AM and send me only the new ones.

Or, to find researchers:

> Get https://github.com/Varun1722/personal-job-search on your own computer and follow its AGENTS.md. Find the people who research LLM inference, with their email addresses, and help me write to them.

The AI app runs it on its own computer in the cloud, so your phone and laptop can be off. That computer must be allowed to use the internet:

| App | Do this once |
|---|---|
| Gemini | Open Settings, then Task settings, and turn on **Network access for remote computer**. Then choose **Task** below the text box and paste. |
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

A page opens in your browser. Fill in the form and press Search. A search takes a few minutes, because it reads each site slowly on purpose. You can save the results to your own Notion.

The page also writes the 8 a.m. prompt for you from your search: open "Get only the new jobs every morning, on your phone".

## Good to know

- LinkedIn is read as a guest, with the Chrome or Edge on your own computer. A cloud computer usually has neither, so it skips LinkedIn. To get those jobs on your phone too, turn on daily job alert emails in LinkedIn, connect your mailbox to your AI app, and add to the prompt: "Also add the jobs from today's LinkedIn job alert emails."
- Some sites refuse cloud computers. The list ends with the names of the sites that could not be read.
- An email address is shown only when the person printed it on their own paper and it clearly belongs to them. For everyone else you get a link to look for their page.
- It never signs in, applies or sends an email. You do that.

## What stays private

Your keys, settings, results and contacts are saved in the `data` folder on the computer that runs it. Git ignores that folder, so it cannot end up on GitHub by accident. The job sites see only your job titles and places, and [OpenAlex](https://openalex.org) sees only your research topic.

Do not put keys on an AI app's cloud computer. Everything above works without them.

## Thanks to

[jobber](https://github.com/fourthgenius/jobber) and [career-ops](https://github.com/career-ops-hq/career-ops), which read most of the job sites ([details](vendor/README.md)), [JobSpy](https://github.com/speedyapply/JobSpy), [Hiring Without Whiteboards](https://github.com/poteto/hiring-without-whiteboards), OpenAlex, arXiv and Europe PMC.
