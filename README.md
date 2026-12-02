# Tournament Manager

Tournament Manager is a web application where organizers can create tournaments just by giving a game, start time, registration deadline, and player cap. The system will automatically set up a roster while also allowing adjustments to matches and updates to current standings.
Additionally, players are free to browse upcoming tournaments and register for ones that are deemed interesting. The system automatically confirms players while space remains, places later registrations onto a waitlist, and promotes the next waitlisted player when someone withdraws, so organizers always have an accurate roster without manual tracking.

## Features

- **Accounts:** sign up, log in and log out (JWT tokens).
- **Browsing:** search, filter (game, skill level, open registration, open spots, started) and sort the tournament list.
- **Hosting:** create tournaments and edit them until they start.
- **Registration:** players are confirmed while spots remain, then waitlisted. When someone withdraws, the next waitlisted player is promoted. Withdrawals close 2 hours before the start.
- **Brackets:** a single-elimination bracket is built when a tournament is created, with byes for player caps that aren't a power of 2. Players are seated as they register.
- **Host dashboard:** view the bracket, registered players and waitlist. Before the start, hosts can swap or remove players. After the start, they declare match winners, and winners move into their next match.
- **Standings:** the tournament page shows how far each player got, and the champion once the final is decided.
- **For players:** the tournament page shows your current match and opponent, and anyone can open a read-only view of the bracket.

## Running locally

1. Install the Python libraries (preferably in a virtual environment) from the backend-database folder: `pip install -r requirements.txt`
2. Create a `.env` file in backend-database containing `SECRET_KEY=<any long random string>`. This signs the login tokens and is kept out of git.
3. Run the backend: `python app.py` (or `python backend-database/app.py` from the root folder). It runs on http://localhost:5000
4. Run the frontend from the frontend folder: `python -m http.server 8000`. It runs on http://localhost:8000

## Running the tests

From the backend-database folder: `python -m unittest -v`

The tests copy the empty `database.db` for each test, so they never change your real data.

## API overview

All routes start with `/api`. Routes marked 🔒 need a login token, and dashboard routes only work for the tournament's host.

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/signup`, `/login` | Create an account / log in |
| GET 🔒 | `/logout`, `/get_id` | Log out / get the logged in user's id |
| GET | `/get_tournaments/<page>` | Tournament list (search, filter and sort through the query string) |
| GET | `/get_filter_options` | Values for the filter dropdowns |
| GET | `/get_tournament/<id>` | One tournament's details |
| GET | `/get_standings/<id>` | Status (upcoming, in progress, complete), champion and standings |
| GET | `/get_bracket/<id>` | Every match with player names, for the public bracket page |
| GET 🔒 | `/my_match/<id>` | The logged in player's current match and opponent, or how their run ended |
| POST 🔒 | `/create_tournament`, `/edit_tournament/<id>` | Create / edit a tournament |
| POST 🔒 | `/register/<id>`, `/withdraw/<id>` | Join / leave a tournament |
| GET 🔒 | `/my_registrations` | The user's status in each tournament they joined |
| GET 🔒 | `/get_joined_tournaments/<page>`, `/get_owned_tournaments/<page>` | My Tournaments lists |
| GET 🔒 | `/get_dashboard_data/<id>` | Host dashboard: tournament, participants and matches |
| POST 🔒 | `/declare_winner/<id>/<match>/<user>` | Host declares a match winner (after the start) |
| POST 🔒 | `/swap_participants/<id>/<user1>/<user2>` | Host swaps two players' starting spots (before the start) |
| POST 🔒 | `/remove_participant/<id>/<user>` | Host removes a player (before the withdrawal cutoff) |
