# Planner

A simple desktop task planner. Add tasks with a due date, priority and
description, tick them off when they're done, and use the tabs, search and
sort options to find what matters today.

## Starting the planner

1. Install Python 3.9 or newer.
2. Install the one required package: `pip install customtkinter`
3. From the planner folder, run: `python main.py --local`

In PyCharm: **Run → Edit Configurations**, set the script to `main.py` and the
parameters to `--local`, then press Run.

Your tasks are saved automatically after every change (in `planner.json`,
next to the program). Nothing to save, nothing lost when you close the window.

## The window at a glance

```
┌──────────────────────────────────────────────────────────┐
│ [ New task...                                          ] │  add-a-task form
│ [ Description (optional)                               ] │
│ [ Due (YYYY-MM-DD) ][Pick date]   [Medium ▾]   [ Add ]   │
├──────────────────────────────────────────────────────────┤
│ [ All | Today | Upcoming | Overdue | Done ]              │  filter tabs
│ [ Search tasks...            ]  Sort by [ Due date ▾ ]   │
├──────────────────────────────────────────────────────────┤
│ Done  Task                   Priority   Due    Edit   ✕  │  your tasks
│  ☐    Write report           [High]     Today  [Edit] ✕  │
│       Intro, methods, results                            │
├──────────────────────────────────────────────────────────┤
│ Saved.                    4 tasks   [Undo delete]        │  status bar
└──────────────────────────────────────────────────────────┘
```

## Adding a task

1. Type a **title** (the only required part).
2. Optionally add a **description**: extra detail about the task.
3. Optionally set a **due date**: type it as `YYYY-MM-DD` (for example
   `2026-12-25`), or click **Pick date** to choose it from a small popup.
4. Choose a **priority**: High, Medium (the default) or Low.
5. Click **Add**, or press **Enter** in the title or description box.

If something is wrong, a red message appears in the status bar, for example
"Please enter a task title." or "Due date must look like YYYY-MM-DD."

### The date picker

Click **Pick date** to open it. Choose the month, day and year from the
dropdowns; the preview line shows the full date (for example "Tuesday,
December 1, 2026"), and the day list adjusts automatically, so February never
offers a 30th. Then:

| Button | What it does |
|---|---|
| **Today** | Jumps to today's date |
| **Select** (or Enter) | Puts the date in the due box |
| **Cancel** (or Esc) | Closes without changing anything |

If you've already typed a valid date, the picker opens on it. You can always
ignore the picker and just type the date.

## Reading the task list

Each task is one row with its own columns:

| Column | What it shows |
|---|---|
| **Done** | A checkbox. Tick it when the task is finished. |
| **Task** | The title in bold, with the description underneath in smaller gray text (long descriptions are shortened here; the full text is in the Edit window). |
| **Priority** | A colored badge: red = High, amber = Medium, blue = Low. Finished tasks turn gray. |
| **Due** | Shown as "Today", "Tomorrow" or a date like "Dec 25, 2026". "—" means no date. **Red** means overdue. |
| **Edit** | Opens the Edit window for that task. |
| **✕** | Deletes the task (you can undo it, see below). |

## Finishing tasks

Tick a task's checkbox to mark it done. It gets a strikethrough, turns gray,
and moves to the bottom of the list. Untick it to bring it back.

## Editing a task

Click **Edit** on any row. You can change the title, due date (typed or with
**Pick date**), priority and description. The description box has room for
several lines. Then:

- **Save** (or Enter in the title or due box) applies your changes.
- **Cancel** (or Esc) closes the window without changing anything.

If the title is empty or the date isn't valid, the window shows the problem
and stays open so you don't lose what you typed.

## Deleting and undoing

Click **✕** to delete a task. An **Undo delete** button appears at the bottom
right of the window.

- Click it, or press **Ctrl+Z** (**Cmd+Z** on a Mac), to bring the task back
  exactly where it was in the list.
- The planner remembers your last 20 deletions, so you can press undo several
  times to restore them one by one, newest first.
- Ctrl+Z doesn't trigger while you're typing in a text box.
- Undo history is cleared when you close the planner.

## Finding tasks

### Filter tabs

| Tab | Shows |
|---|---|
| **All** | Every task |
| **Today** | Unfinished tasks due today |
| **Upcoming** | Unfinished tasks due after today |
| **Overdue** | Unfinished tasks whose due date has passed |
| **Done** | Finished tasks |

Tasks with no due date only appear under **All** (and **Done** once finished).

### Search

Type in the **Search tasks...** box to narrow the list as you type. It looks
at both titles and descriptions and ignores capital letters. Search works
together with the tabs: for example, search "report" on the **Overdue** tab to
see only overdue tasks that mention "report".

### Sort

Use the **Sort by** menu:

| Option | Order |
|---|---|
| **Due date** | Earliest first; tasks with no date last; ties go to the higher priority |
| **Priority** | High, then Medium, then Low; ties go to the earlier due date |
| **Title A-Z** | Alphabetical |
| **Newest first** | The most recently added task at the top |

Finished tasks always stay at the bottom, whichever sort you pick.

## The status bar

The bottom line tells you what just happened ("Saved.", "Task updated.",
"Deleted "Write report".", "Restored "Write report"."). Problems show in red.
On the right, the counter shows how many tasks you have, or "Showing 3 of 8"
when a tab or search is hiding some of them.

## Keyboard shortcuts

| Keys | Where | Action |
|---|---|---|
| Enter | Title or description box | Add the task |
| Enter | Edit window (title or due box) | Save |
| Enter / Esc | Date picker | Select / cancel |
| Esc | Edit window | Cancel |
| Ctrl+Z / Cmd+Z | Main window | Undo the last delete |

## Troubleshooting

- **"My task disappeared."** Check the tab and the search box. A task hidden
  by a filter still exists; switch to **All** and clear the search. If you
  deleted it, press **Undo delete**.
- **"Due date must look like YYYY-MM-DD."** Use four-digit year, two-digit
  month and day, separated by dashes: `2026-03-07`. Or use **Pick date**.
- **A task isn't under Today or Upcoming.** Those tabs only show unfinished
  tasks that have a due date.
- **The window won't open.** Make sure `customtkinter` is installed
  (`pip install customtkinter`) and that you started it with `--local`.
