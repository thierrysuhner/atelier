# Requirements: large-sports-club

> Software for our tennis and badminton club. The club manages its members (with a yearly fee that is paid or still open) and its teams with their players. Members book courts for a time slot; two bookings for the same court must never overlap, and a member can only hold a few bookings at once. During club matches a referee enters the score point by point, and everyone else follows a live scoreboard in the browser that updates on its own. Once a day a background job finds members whose fee is overdue and writes reminder messages for them that the board can see. The board (admins) manages members, teams and courts; normal members only book and watch. Everything must survive a restart. We think it should be split into a few services: one for members and teams, one for court bookings, one for the live scores, plus the reminder job, behind one web front end.

## REQ-001 — Member login with e-mail and password

*functional, must*

The system shall let members log in with their e-mail address and password.

**Acceptance criteria**

- **REQ-001-AC1**: Given a member with a valid e-mail address and password, when the member submits those credentials, then the member is logged in.
- **REQ-001-AC2**: Given invalid credentials, when they are submitted, then the login is refused and no session is created.

## REQ-002 — Admin and member roles

*functional, must*

The system shall distinguish admins from normal members by an admin flag and shall allow only admins to manage members, teams, courts and matches while normal members may book courts and watch scores.

**Acceptance criteria**

- **REQ-002-AC1**: Given a logged-in member without the admin flag, when the member attempts to manage members, teams, courts or matches, then access is denied.
- **REQ-002-AC2**: Given a member whose admin flag was set by an admin, when that member logs in after the flag change, then member, team, court and match management are available to the member.
- **REQ-002-AC3**: Given a logged-in normal member, when the member books a court or views live scores, then the action is allowed.

## REQ-003 — Stored member data

*functional, must*

The system shall store for each member only name, e-mail address, password, admin flag and yearly fee status.

**Acceptance criteria**

- **REQ-003-AC1**: Given a member is created, when the member record is stored, then it contains name, e-mail address, password, admin flag and fee status.
- **REQ-003-AC2**: Given a stored member, when the member data is displayed or exported, then no member data fields beyond name, e-mail address, admin flag and fee status are shown.

## REQ-004 — Admin member management

*functional, must*

The system shall let admins create and edit members, set or clear the admin flag, and mark a member's yearly fee as paid.

**Acceptance criteria**

- **REQ-004-AC1**: Given an admin, when the admin creates or edits a member, then the changed member data is stored.
- **REQ-004-AC2**: Given an admin, when the admin sets the admin flag for a member, then that member gains admin rights at the next login.

## REQ-005 — Team management and player assignment

*functional, must*

The system shall let admins create and edit teams with a sport and players, and shall allow a member to belong to at most one team per sport.

**Acceptance criteria**

- **REQ-005-AC1**: Given an admin, when the admin creates or edits a team and picks its players by member name without any member ids being shown, then the team is stored and the team list shows the players' names.
- **REQ-005-AC2**: Given a member already assigned to a tennis team, when an admin assigns the member to another tennis team, then the assignment is rejected.
- **REQ-005-AC3**: Given a member assigned to a tennis team, when an admin assigns the member to a badminton team, then the assignment is accepted.

## REQ-006 — Court management

*functional, must*

The system shall let admins create and edit courts and shall assign each court to exactly one sport, tennis or badminton.

**Acceptance criteria**

- **REQ-006-AC1**: Given an admin, when the admin creates or edits a court with a sport, then the court and its sport are stored.
- **REQ-006-AC2**: Given an existing court, when the admin changes its sport to the other allowed sport, then the change is stored.

## REQ-007 — Court booking rules

*functional, must*

The system shall let members book fixed 60-minute court slots between 08:00 and 22:00 up to 14 days ahead, hold at most 3 open bookings at once, and book for themselves alone.

**Acceptance criteria**

- **REQ-007-AC1**: Given a member, when the member books a 60-minute court slot that starts between 08:00 and 22:00 and lies at most 14 days ahead, then the booking is stored for that member.
- **REQ-007-AC2**: Given a member who already holds 3 open bookings, when the member requests another booking, then the booking is rejected.
- **REQ-007-AC3**: Given a booking request outside 08:00-22:00 or more than 14 days ahead, when it is submitted, then the booking is rejected.
- **REQ-007-AC4**: Given a member books a court, when the booking is stored, then it is for that member alone.

## REQ-008 — No overlapping bookings per court

*functional, must*

The system shall never store two overlapping bookings for the same court.

**Acceptance criteria**

- **REQ-008-AC1**: Given an existing booking for a court in a time slot, when another booking with an overlapping time is requested for the same court, then the new booking is rejected.
- **REQ-008-AC2**: Given two adjacent 60-minute slots for the same court, when both are booked, then both bookings are accepted.

## REQ-009 — Booking cancellation

*functional, must*

The system shall let a member cancel their booking until the booked slot starts.

**Acceptance criteria**

- **REQ-009-AC1**: Given a future booking owned by a member, when the member cancels it before the slot starts, then the booking is cancelled and no longer counts as open.
- **REQ-009-AC2**: Given a booking whose slot has already started, when the member attempts to cancel it, then the cancellation is rejected.

## REQ-010 — Admin booking for a club match

*functional, must*

The system shall let admins book a court for a club match, subject to the same no-overlap rule as member bookings.

**Acceptance criteria**

- **REQ-010-AC1**: Given a free court slot, when an admin books that court for a club match, then the booking is stored.
- **REQ-010-AC2**: Given an existing booking for a court in a time slot, when an admin books the same court for a club match with an overlapping time, then the admin booking is rejected.
- **REQ-010-AC3**: Given an admin schedules a club match, when the match's 60-minute court slot is stored, then the court is booked for that slot and the match is refused if that slot is already booked.

## REQ-011 — Scheduled club matches

*functional, must*

The system shall let admins create scheduled club matches with date and time, sport, home team, away team and court.

**Acceptance criteria**

- **REQ-011-AC1**: Given an admin, when the admin creates a match with date and time, sport, home team, away team and court, then the match is stored as scheduled and the match list shows the court and team names rather than ids.
- **REQ-011-AC2**: Given an admin creates a match with a missing required field, when the admin submits it, then the match is rejected.

## REQ-012 — Referee point-by-point score entry

*functional, must*

The system shall let a logged-in admin acting as referee select a scheduled match and enter the score point by point, with the ability to undo the last entry.

**Acceptance criteria**

- **REQ-012-AC1**: Given a scheduled match, when an admin selects it as referee and enters a point, then the match score is updated accordingly.
- **REQ-012-AC2**: Given a score entry has been made, when the referee undoes the last entry, then the score returns to its state before that entry.
- **REQ-012-AC3**: Given a logged-in normal member, when the member attempts to enter a match score, then access is denied.

## REQ-013 — Tennis scoring rules

*functional, must*

The system shall score tennis matches point by point with standard points, games, sets, a 6-game set with 2-game lead, a tiebreak at 6-6, and best of 3 sets.

**Acceptance criteria**

- **REQ-013-AC1**: Given a tennis set reaches 6-6, when the next game starts, then it is played as a tiebreak.
- **REQ-013-AC2**: Given a tennis set is at 6-5, when the leading side wins the next game, then the set ends 7-5.
- **REQ-013-AC3**: Given a tennis match, when one side has won two sets, then the match is decided as best of 3.

## REQ-014 — Badminton scoring rules

*functional, must*

The system shall score badminton matches with rally points to 21, a 2-point lead required to win a game, a hard cap at 30, and best of 3 games.

**Acceptance criteria**

- **REQ-014-AC1**: Given a badminton game is at 20-20, when one side reaches 22-20, then that side wins the game.
- **REQ-014-AC2**: Given a badminton game is at 29-29, when one side scores the next point, then that side wins the game 30-29.
- **REQ-014-AC3**: Given a badminton match, when one side has won two games, then the match is decided as best of 3.

## REQ-015 — Automatic match finish and result correction

*functional, must*

The system shall automatically finish a match when its scoring rules decide it, and shall let an admin correct a finished result afterwards.

**Acceptance criteria**

- **REQ-015-AC1**: Given a match in progress, when the scoring rules decide the match, then the match is automatically marked finished.
- **REQ-015-AC2**: Given a finished match, when an admin corrects its result, then the corrected result is stored and shown.

## REQ-016 — Public live scoreboard with automatic updates

*functional, must*

The system shall provide a browser live scoreboard that anyone can view without logging in, updates on its own within 2 seconds of a score entry, and keeps finished results visible.

**Acceptance criteria**

- **REQ-016-AC1**: Given a visitor without a login, when the visitor opens the live scoreboard, then a live match shows its current game score and points (tennis points 0/15/30/40/Ad) and a finished match shows the full score with each finished tennis set and each finished badminton game written as 'N:M' (e.g. '6:0', '7:5', '22:20') plus the winning team's name.
- **REQ-016-AC2**: Given a referee enters a new point, when the scoreboard is open in a browser, then the new score is visible within 2 seconds without a manual reload.
- **REQ-016-AC3**: Given a match has finished, when a visitor opens the scoreboard, then the finished result remains visible showing each finished tennis set and each finished badminton game as 'N:M' plus the winning team's name.
- **REQ-016-AC4**: Given any text supplied by the server, for example a team name, when it is shown on any page including the public scoreboard, then it is shown as plain text and is never interpreted as markup.

## REQ-017 — Yearly club fee configuration and payment status

*functional, must*

The system shall let the board set one club-wide fee amount per year and a fixed yearly due date of 31 March, store each member's fee as paid or open, and let admins mark it paid manually.

**Acceptance criteria**

- **REQ-017-AC1**: Given the board sets the club-wide fee amount for a year, when a member's fee record for that year is shown, then it uses that amount.
- **REQ-017-AC2**: Given a member's fee has not been marked paid by 31 March of that year, when the fee status is read, then it is open.
- **REQ-017-AC3**: Given an admin marks a member's fee as paid, when the fee status is read, then it is paid.

## REQ-018 — Daily overdue-fee reminder job

*functional, must*

The system shall run a daily background job that finds members whose yearly fee is overdue and writes reminder messages for the board, containing member name, amount and days overdue, without sending e-mail.

**Acceptance criteria**

- **REQ-018-AC1**: Given a member whose fee is unpaid after the due date and for whom no reminder exists yet for that overdue year, when the daily job runs, then a reminder message for that member is written.
- **REQ-018-AC2**: Given reminder messages exist, when an admin opens the board's reminder list, then each entry shows the member name, fee amount and number of days overdue.
- **REQ-018-AC3**: Given the daily job writes reminders, when it finishes, then no e-mail has been sent to members.

## REQ-019 — Data survives restart

*non-functional, must*

The system shall persist all stored data so that members, teams, courts, bookings, matches, scores, fees and reminders survive a restart of the system.

**Acceptance criteria**

- **REQ-019-AC1**: Given stored members, teams, courts, bookings, matches, scores, fees and reminders, when the system is restarted, then all of that data is still present and unchanged.

## REQ-020 — Daily backups

*non-functional, must*

The system shall create one backup of its stored data every day; no formal availability target applies beyond restart recovery.

**Acceptance criteria**

- **REQ-020-AC1**: Given the system runs for a full day, when the day ends, then one daily backup of the stored data exists.
- **REQ-020-AC2**: Given a daily backup exists, when the data is restored from it, then the stored data is recovered.

## REQ-021 — Capacity for club size and live viewers

*non-functional, must*

The system shall handle up to 300 members, 15 teams, 8 courts, about 60 bookings per day, 5 simultaneous matches and 200 concurrent live-scoreboard viewers.

**Acceptance criteria**

- **REQ-021-AC1**: Given 300 members, 15 teams, 8 courts and about 60 bookings per day, when the system operates at that load, then bookings and member/team administration remain usable.
- **REQ-021-AC2**: Given 5 matches are being scored at the same time, when 200 viewers have the live scoreboard open, then the scoreboard still updates within the 2-second limit defined in REQ-016-AC2.

## REQ-022 — Service split with one web front end

*non-functional, must*

The system shall be split into a members-and-teams service, a court-booking service, a live-score service, a reminder job and one web front end.

**Acceptance criteria**

- **REQ-022-AC1**: Given the deployed system, when its services are listed, then the members-and-teams service, the court-booking service, the live-score service, the reminder job and one web front end are present.
- **REQ-022-AC2**: Given a user interacts with the system, when the user opens the web interface, then all member, booking and scoreboard functions are reachable through that one web front end.

## REQ-023 — Admin-created member accounts with initial password

*functional, must*

The system shall let an admin create a member account and set an initial password for it.

**Acceptance criteria**

- **REQ-023-AC1**: Given an admin, when the admin creates a member account and sets an initial password, then the member can log in with the member's e-mail address and that initial password.
- **REQ-023-AC2**: Given a member account exists, when no admin has created it, then no member account is present in the system.

## REQ-024 — Member password change after login

*functional, must*

The system shall let a logged-in member change their own password.

**Acceptance criteria**

- **REQ-024-AC1**: Given a logged-in member, when the member changes the password, then logging in with the new password succeeds.
- **REQ-024-AC2**: Given a member has changed the password, when the member tries to log in with the old password, then the login is refused.

## REQ-025 — Overdue fee does not block booking

*functional, must*

The system shall not restrict court booking for a member because of an overdue yearly fee.

**Acceptance criteria**

- **REQ-025-AC1**: Given a member whose yearly fee is overdue, when the member books a free court slot within the booking rules, then the booking is accepted.
- **REQ-025-AC2**: Given a member whose yearly fee is overdue, when the member opens the booking function, then it is available to the member.

## REQ-026 — One reminder per member per overdue year

*functional, must*

The system shall write at most one reminder message per member per overdue year, and the daily job shall not write another reminder while the first one still exists.

**Acceptance criteria**

- **REQ-026-AC1**: Given a reminder for an overdue member already exists, when the daily job runs again in the same overdue year, then no additional reminder for that member is written.
- **REQ-026-AC2**: Given a member with an overdue fee and no existing reminder, when the daily job runs, then exactly one reminder for that member is written.

## REQ-027 — Deleting a member cancels future bookings

*functional, must*

The system shall cancel all future bookings of a member when an admin deletes that member.

**Acceptance criteria**

- **REQ-027-AC1**: Given a member with future bookings, when an admin deletes the member, then those bookings are cancelled and their court slots become bookable again.
- **REQ-027-AC2**: Given a member has been deleted, when the member list is shown, then the deleted member no longer appears.

## REQ-028 — Member views and cancels own bookings

*functional, must*

The system shall show a logged-in member their own open bookings (court name, start, end) and let them cancel each future booking from that list, backed by a read-only endpoint that returns only the logged-in member's own open bookings.

**Acceptance criteria**

- **REQ-028-AC1**: Given a logged-in member with open bookings, when the member opens 'My bookings', then each entry shows court name, start and end.
- **REQ-028-AC2**: Given a future booking in that list, when the member presses Cancel, then the booking is cancelled and no longer counts as open, as defined in REQ-009-AC1.
- **REQ-028-AC3**: Given the own-bookings endpoint, when a member calls it, then only that member's own open bookings are returned.

## Open questions

- **Q-001** (answered): How do members and admins log in, and how are the two roles told apart? → Members log in with e-mail + password; admins are members with an 'admin' flag set by the board.
- **Q-002** (answered): What are the booking rules: court opening hours, slot length, how many open bookings a member may hold at once, how far ahead can they book, and may they cancel? → Courts open 08:00–22:00, fixed 60-minute slots, max 3 open bookings per member, up to 14 days ahead, cancellation allowed until the slot starts.
- **Q-003** (answered): What exactly counts as an overdue fee, and what should the reminder message contain and be seen by? → One yearly fee per member with a fixed due date (e.g. 31 March); fees unpaid after that date are overdue; reminder lists member name, amount and days overdue; board sees a list, nothing is e-mailed.
- **Q-004** (answered): How does the referee enter a club match score, and which scoring format applies? → Referee is any logged-in admin who picks a scheduled match; tennis: points → games → sets (best of 3); badminton: rally points to 21 (best of 3); the last entry can be undone.
- **Q-005** (answered): What update delay is acceptable on the live scoreboard, and how many matches and viewers must it handle at once? → New score visible within 2 seconds; up to 5 simultaneous matches and about 200 concurrent viewers.
- **Q-006** (answered): What are the rough sizes: how many members, teams and courts, and how many bookings per day? → About 300 members, 15 teams, 8 courts, around 60 bookings per day.
- **Q-007** (answered): How is the yearly fee amount set and how is a fee marked as paid? → The board sets one club-wide fee amount per year and marks each member as paid manually.
- **Q-008** (answered): Who creates a scheduled club match and which data does it contain? → Admins create matches with date/time, sport, home team, away team and court.
- **Q-009** (answered): What are the rules for assigning players to teams? → A member may belong to at most one team per sport.
- **Q-010** (answered): Are courts dedicated to tennis or badminton, and can bookings be made for more than the booking member? → Each court is assigned to one sport (tennis or badminton), and any member may book any court. A booking is for the member alone. Admins may also book a court for a club match; those bookings follow the same no-overlap rule.
- **Q-011** (answered): Who may view the live scoreboard, and what happens to a score after the match ends? → Anyone can view live scores without logging in; finished results remain visible.
- **Q-012** (answered): What concrete availability and backup requirements apply to the stored data? → No formal availability target; only daily backups and recovery after restart are required.
- **Q-013** (answered): Which exact tennis scoring rules must the point-by-point entry follow? → Standard: 6 games with 2-game lead, tiebreak at 6-6, best of 3 sets
- **Q-014** (answered): Which exact badminton scoring rules must the point-by-point entry follow? → Rally to 21, win by 2, cap at 30
- **Q-015** (answered): How does a referee finish a match, and may a finished score be corrected afterwards? → Auto-finish; admin can correct finished results
- **Q-016** (answered): Which member data must be stored beyond name, e-mail, password, admin flag and fee status? → Only those fields
- **Q-017** (answered): How are member accounts created and how does a member get an initial password? → An admin creates the member account and sets an initial password, which the member can change after logging in.
- **Q-018** (answered): May a member with an overdue yearly fee still book courts? → Yes, an overdue fee does not block booking.
- **Q-019** (answered): Should the daily reminder job create a new reminder every day for the same overdue member, or only one reminder per member per overdue period? → Only one reminder per member per overdue year; the job does not write a second one while the first is still there.
- **Q-020** (answered): What should happen to a member's future bookings when the board deletes that member? → Deleting a member also cancels their future bookings.
