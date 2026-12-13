# Design decisions

## D-001 — Programming language and framework

**Chosen:** Python with FastAPI for the web front end and all services

**Alternatives:** Node.js with Express; Java with Spring Boot

**Why:** The developer chose Python with FastAPI (Q-021); it fits the small HTTP/JSON services and the background jobs.

**Affects:** Web Front End, Members and Teams Service, Court Booking Service, Live Score Service, Reminder Job

## D-002 — Data storage

**Chosen:** One relational PostgreSQL database shared by all services

**Alternatives:** One database per service; Document store

**Why:** The developer chose one shared PostgreSQL database (Q-022); it also gives REQ-019 (data survives restart) and REQ-020 (daily backup) for free.

**Affects:** Database, Members and Teams Service, Court Booking Service, Live Score Service, Reminder Job, Backup Job

## D-003 — Live scoreboard update mechanism

**Chosen:** Browser polls the JSON endpoint of the scoreboard controller every 1-2 seconds

**Alternatives:** WebSocket push; Server-sent events

**Why:** The developer chose browser polling (Q-023); with at most 5 matches and 200 viewers a 1-2 s poll is well within the 2-second limit (REQ-016-AC2, REQ-021-AC2) and keeps the live-score service stateless.

**Affects:** ScoreboardPoller, ScoreboardController, ScoreService

## D-004 — Communication between the split services

**Chosen:** Web front end calls each service over HTTP/JSON; services mostly read and write the shared database. The remaining cross-service calls are: MemberAdminService -> BookingService.cancelFutureBookingsForMember (delete a member), MatchService -> TeamService.getTeam (team check and team names), MatchService -> BookingService.bookCourtForMatch (reserve the match slot), ScoreService -> MatchService.getMatch/updateMatchStatus, ScoreService -> TeamService.getTeam (team names on the scoreboard), ReminderService -> FeeService.ensureFeeRecordsForYear and FeeService.listOpenFeeRecords. No component reads another component's repository.

**Alternatives:** Message broker between services; Strict service isolation with one database each; Let the reminder job read the members/fees repositories directly

**Why:** The developer chose HTTP/JSON plus a shared database (Q-024); every cross-service call above is needed by an acceptance criterion, travels over a declared component interface (Booking API, Members API, Fee API) and no service reaches into another service's repository.

**Affects:** Web Front End, Members and Teams Service, Court Booking Service, Live Score Service, Reminder Job, MatchService, ScoreService, ReminderService, MemberAdminService, TeamService, FeeService, CourtService, BookingService

## D-005 — The board role

**Chosen:** The board is an admin with the admin flag; no extra role or actor

**Alternatives:** Separate board role; Separate board login

**Why:** The developer answered that the board is an admin with the admin flag (Q-025), so setting fees and reading reminders reuse the admin authorisation.

**Affects:** FeeService, ReminderService, FeeController, ReminderController

## D-006 — Scoring rules per sport

**Chosen:** One scorer class per sport (TennisScorer, BadmintonScorer) selected by ScoreService by the match sport

**Alternatives:** One scorers class with if/else on sport; Rule engine

**Why:** The tennis and badminton rules differ completely (REQ-013 vs REQ-014) and are the most error-prone part; separate classes keep each rule set testable and allow a further sport later.

**Affects:** TennisScorer, BadmintonScorer, ScoreService

## D-007 — Undo of score entries

**Chosen:** Every point entry pushes the previous score state (including the finished sets/games pairs) onto a history list stored with the match score; undo pops it

**Alternatives:** Recompute the score from the point log; Software undo stack in memory

**Why:** REQ-012-AC2 requires the exact previous state, and the history must survive a restart like all other data (REQ-019); a stored state stack gives both.

**Affects:** MatchScore, TennisScorer, BadmintonScorer

## D-008 — Where booking rules are enforced

**Chosen:** All booking rules (time window, 14 days, 3 open bookings, overlap, cancellation) live in BookingService only

**Alternatives:** Checks in the web front end; Database triggers

**Why:** The court-booking service is the only writer of bookings; keeping the rules in one place makes the rejections of REQ-007, REQ-008, REQ-009 and REQ-010 consistent for member and admin bookings.

**Affects:** BookingService, BookingController

## D-009 — One reminder per member per overdue year

**Chosen:** ReminderRepository checks memberId+year and the reminder table has a unique constraint on them

**Alternatives:** Check only in the job code; Allow duplicates and filter in the view

**Why:** REQ-026 forbids a second reminder while the first still exists; a database constraint makes it true even if the job runs twice.

**Affects:** ReminderRepository, ReminderService, Reminder

## D-010 — Backup as its own component

**Chosen:** A separate Backup Job component next to the five components of REQ-022, with a BackupController in the web front end for restoring

**Alternatives:** Backup inside the reminder job; Backup inside the database server

**Why:** REQ-020 needs a scheduled job independent of the reminder job, and REQ-022-AC2 requires the restore to be reachable through the one web front end; REQ-022 only requires those five services to be present, so an extra small job component does not conflict.

**Affects:** Backup Job, BackupService, BackupJob, BackupController

## D-011 — Fee data model and source of truth for fee status

**Chosen:** One club-wide FeeSchedule per year plus exactly one FeeRecord per member and year (amount, paid flag); the FeeRecord is the single source of truth. FeeService.ensureFeeRecord creates a missing record from the FeeSchedule amount, setYearlyFee rewrites the amount of all records of the year, markPaid sets the record paid and mirrors MemberRecord.feeStatus in the same transaction, and listMembers/getFeeRecord read the FeeRecord

**Alternatives:** Only a paid flag on the member; Fee stored per team; Two independent copies of the fee status

**Why:** REQ-017-AC1 needs one amount per year reused by all fee records, REQ-017-AC2/AC3 need a per-year paid flag, REQ-003 allows the member to expose only a fee status; the record is authoritative and the member field is only a mirror.

**Affects:** FeeSchedule, FeeRecord, FeeService, FeeRepository, MemberRecord, MemberAdminService

## D-012 — Password storage

**Chosen:** The password field of the member holds a salted hash; the design field name stays 'password' as REQ-003 asks

**Alternatives:** Plain text password; Separate credential entity

**Why:** REQ-003 names only the five member fields, so no extra credential class is added, while the value stored is hashed to keep logins safe.

**Affects:** MemberRecord, AuthService

## D-013 — Deployment

**Chosen:** One single deployment node 'Application Server' running the web front end, the three services, the two jobs and the Database component; it is the machine the program and its PostgreSQL database run on

**Alternatives:** One container per service; Separate host per service; An extra node 'Database Server' running only the Database component

**Why:** The club scale of REQ-021 (300 members, 200 viewers) is small, a local machine is enough, and the shared database makes the split into services about code, not about hosts.

**Affects:** Application Server, Database, Deployment

## D-014 — Member list output

**Chosen:** MemberAdminService.listMembers returns only name, e-mail address, admin flag and fee status

**Alternatives:** Return the full entity and hide fields in the front end

**Why:** REQ-003-AC2 forbids showing more fields than these, so the service itself only exposes the allowed projection.

**Affects:** MemberAdminService, MemberAdminController

## D-015 — Fee record lifecycle for every member and year

**Chosen:** A FeeRecord is created lazily but reliably: FeeService.ensureFeeRecord(memberId, year) with FeeRepository.findOrCreate is called by MemberAdminService.createMember for the current year, and FeeService.ensureFeeRecordsForYear(year) is called by ReminderService.createOverdueReminders for the overdue year, and markPaid/getFeeRecord also ensure the record before using it

**Alternatives:** Create all fee records in a yearly batch job; Let the reminder job only read existing records

**Why:** Without a creation path a new member never has a fee record, so the fee status could never read open and no overdue reminder could ever be produced (REQ-017-AC2, REQ-018-AC1, REQ-026-AC2); an idempotent ensure operation plus a unique constraint makes the record exist exactly once.

**Affects:** FeeService, FeeRepository, MemberAdminService, ReminderService, FeeRecord

## D-016 — Live score state creation and status source of truth

**Chosen:** ScoreService.startMatch(matchId) reads the match through the Booking API and creates the MatchScore(sport, IN_PROGRESS) on the referee's first selection; MatchScore.status is the source of truth for live/finished and ScoreService propagates IN_PROGRESS/FINISHED to Match.status through MatchService.updateMatchStatus; undoLastEntry propagates IN_PROGRESS in the same way when it reopens a finished match

**Alternatives:** Create the MatchScore already in MatchService.scheduleMatch; Keep Match.status as the only status and derive the scoreboard from it; Only propagate on start and finish, not on undo

**Why:** The scorers need a score state with the match sport, which only the court-booking service knows, so it must be created from the match read over the Booking API; a single source of truth plus explicit propagation, including on undo, prevents the two statuses from diverging (REQ-012-AC1, REQ-015-AC1, REQ-016-AC1).

**Affects:** ScoreService, MatchScore, MatchScoreRepository, Match, MatchService, MatchRepository

## D-017 — Component interfaces for fees, reminders, backup and the database

**Chosen:** Every function is reached through the one web front end: the Members and Teams Service also provides a Fee API (used by FeeController and the Reminder Job), the Reminder Job provides a Reminder API, the Backup Job provides a Backup API, and a Database component provides the shared Database that every service and job requires

**Alternatives:** Let the front end talk to job classes directly without a component interface; Model the database only as a deployment node

**Why:** REQ-022-AC2 requires member, booking, scoreboard, fee and backup functions to be reachable through the one web front end, and every relation must travel over a declared component interface; REQ-019/REQ-020 need the persistence anchored to a component.

**Affects:** Web Front End, Members and Teams Service, Reminder Job, Backup Job, Database, FeeController, BackupController, ReminderController

## D-018 — No cross-component repository access and undo propagation

**Chosen:** The Reminder Job talks to the members-and-teams data only through the Fee API: FeeService gains ensureFeeRecordsForYear(year) and listOpenFeeRecords(year); ReminderService no longer depends on MemberRepository or FeeRepository, and the Reminder Job component requires only Database and Fee API. ScoreService.undoLastEntry propagates IN_PROGRESS via MatchService.updateMatchStatus and scenario SC-12 shows that message

**Alternatives:** Declare the repository accesses as part of the Members and Teams component interface; Remove the IN_PROGRESS propagation from undoLastEntry and leave the match status unchanged

**Why:** No service reaches into another service's repository, so the job must use the declared Fee API; member names are resolved inside the members-and-teams service, which also keeps REQ-003-AC2 output rules in one place. The documented undo postcondition must be visible in the sequence diagram (REQ-012-AC2, REQ-015-AC1).

**Affects:** ReminderService, FeeService, FeeRepository, MemberRepository, FeeRecord, Reminder Job, ScoreService, MatchService, SC-12

## D-019 — Deployment node of the Database component

**Chosen:** The 'Application Server' node runs the web front end, the three services, both jobs and the Database component; no separate empty database node exists

**Alternatives:** Move the Database component to a 'Database Server' node and leave it empty on the Application Server; Keep both nodes and deploy everything twice

**Why:** A Database component is the program's data access and runs wherever the program runs, so the co-located setup is correct and no empty node stays in the model.

**Affects:** Application Server, Database, D-013

## D-020 — Read-only list endpoints for courts, teams, members and matches

**Chosen:** Read-only JSON endpoints served by the web front end: GET /api/courts (courtId, name, sport), GET /api/teams (teamId, name, sport, playerIds, playerNames), GET /api/members/names (memberId, name; admin only), GET /api/matches (matchId, dateTime, sport, status, courtId, courtName, homeTeamId, awayTeamId, homeTeamName, awayTeamName), GET /api/bookings/mine (bookingId, courtName, start, end). None except the member names needs the admin flag.

**Alternatives:** Serve the lists from the existing HTML pages only; Add repositories or a separate read service; Require the admin flag on the list endpoints

**Why:** The member booking form needs the court list, the match form and match list need the team and match lists, the team form needs member names and the public scoreboard needs team names, all through the one web front end (REQ-022-AC2); reading club-wide data is harmless, so no admin flag is needed except for member data (REQ-002-AC3, REQ-003-AC2).

**Affects:** TeamCourtController, CourtService, TeamService, MemberAdminService, MatchAdminController, MatchService, CourtRepository, TeamRepository, MatchRepository, BookingRepository, Web Front End

## D-021 — Team names in the scoreboard answer and the single-page layout

**Chosen:** ScoreService.getScoreboard and ScoreboardController.getScoreboard keep all existing fields and add homeTeamName, awayTeamName, finishedSets, finishedGames and winnerTeamName per entry; the web front end renders src/index.html as one page with the login/change-password block, the admin Members, Teams, Courts, Club matches and Backups sections, the member Book-a-court and My bookings sections and the public live scoreboard section, all reachable from that one page

**Alternatives:** Separate pages per function; Show only team ids on the scoreboard; Resolve team names in the browser by an extra call per entry

**Why:** REQ-016-AC1/REQ-022-AC2 require an understandable public scoreboard and one reachable front end; resolving the names in the live-score service keeps the browser to one poll per 1-2 s (D-003) and keeps the polling load at 200 viewers manageable (REQ-021-AC2).

**Affects:** ScoreService, ScoreboardController, ScoreboardPoller, IndexPage, Live Score Service, Web Front End, SC-13

## D-022 — Scoreboard score representation and safe rendering

**Chosen:** Finished sets/games are stored and exposed as arrays of [home, away] pairs (MatchScore.finishedSets/finishedGames, MatchScoreRepository.findFinished, ScoreService.getScoreboard) and the winning team's name is resolved by ScoreService; IndexPage.formatScore renders each finished set/game as 'h:a', shows the current game and tennis points 0/15/30/40/Ad for a live match and the full score plus winnerTeamName for a finished match. IndexPage.render and formatScore insert every server-supplied value as plain text (textContent/escaping), so no value is ever interpreted as markup

**Alternatives:** Send formatted score strings from the service; Render the scoreboard with unescaped HTML templates; Resolve the winner name in the browser

**Why:** The developer asked for pair arrays plus a formatScore helper and plain-text insertion; pairs keep the service free of presentation rules and the escaping rule satisfies REQ-016-AC4 on every page, including team names on the public scoreboard.

**Affects:** MatchScore, MatchScoreRepository, ScoreService, ScoreboardController, IndexPage, ScoreboardPoller, Live Score Service, Web Front End

## D-023 — Names instead of ids in pickers and lists

**Chosen:** TeamService.saveTeam keeps storing playerIds while Team gains playerNames resolved through MemberRepository; TeamService.getTeam and listTeams return the players' names; TeamCourtController.listMembers (GET /api/members/names, admin only) serves {memberId, name} for the team form, the memberId only as hidden option value; MatchService.listMatches carries courtName and both team names and CourtService.listCourts carries the court name

**Alternatives:** Show ids in the pickers; Let the browser resolve names by extra calls; Store player names instead of ids

**Why:** REQ-005-AC1 and REQ-011-AC1 require picking and listing by name without showing ids; keeping ids as the stored reference and adding names for display keeps REQ-003-AC2 (no member field beyond name shown) and avoids N extra browser calls.

**Affects:** Team, TeamService, TeamCourtController, MemberAdminService, MatchService, CourtService, IndexPage

## D-024 — My bookings for the logged-in member

**Chosen:** GET /api/bookings/mine (read-only JSON) and the My bookings section of IndexPage are backed by BookingController.listMyBookings -> BookingService.listMyBookings(memberId) -> BookingRepository.findOpenByMember(memberId); each entry carries bookingId, courtName, start and end and a Cancel button that uses the existing cancellation route

**Alternatives:** Reuse the existing booking list HTML page; Return all bookings and filter in the browser; Let the browser call the court service for names

**Why:** REQ-028 demands a read-only endpoint returning only the logged-in member's own open bookings with court name, start and end and a cancel action per future booking; reading through the booking service keeps the ownership filter and the court-name resolution server-side.

**Affects:** BookingController, BookingService, BookingRepository, CourtRepository, IndexPage, UC-07

## D-025 — Scheduling a match reserves the court in one transaction

**Chosen:** MatchService.scheduleMatch(adminId, dateTime, sport, homeTeamId, awayTeamId, courtId) stores the match and calls BookingService.bookCourtForMatch(adminId, courtId, dateTime, matchId) for the match's 60-minute slot inside the same database transaction; a refused booking rolls the match insert back, so no match is stored

**Alternatives:** Book the court in a second admin step; Book the court first and create the match afterwards; Check the slot in MatchService without a booking

**Why:** REQ-010-AC3 requires the court to be booked for the match slot and the match to be refused when the slot is already booked; one transaction over the shared database (D-002) guarantees that a stored match always has its slot reserved and that a refused booking leaves no match row.

**Affects:** MatchService, MatchAdminController, BookingService, BookingRepository, MatchRepository, SC-20, UC-09
