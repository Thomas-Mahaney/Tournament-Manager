# Tests for the backend. Run from the backend-database folder with:  python -m unittest -v
# Each test gets its own copy of the empty database.db, so the real databases are never touched.
import contextlib
import datetime
import os
import shutil
import sqlite3
import tempfile
import unittest

os.environ.setdefault('SECRET_KEY', 'test-only-secret-key-that-is-long-enough')

import app as backend
from flask_jwt_extended import create_access_token

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EMPTY_DATABASE = os.path.join(BASE_DIR, 'database.db')


class BackendTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.database = os.path.join(self.temp_dir, 'test.db')
        shutil.copy(EMPTY_DATABASE, self.database)
        self.original_database = backend.DATABASE_NAME
        backend.DATABASE_NAME = self.database
        self.client = backend.app.test_client()

    def tearDown(self):
        backend.DATABASE_NAME = self.original_database
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # HELPERS

    # Usage: with self.connect() as connection: ...  (commits, then closes)
    @contextlib.contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def make_user(self, name):
        with self.connect() as connection:
            return connection.execute("INSERT INTO Users (username, password) VALUES (?, 'x')", (name,)).lastrowid

    def auth(self, user_id):
        with backend.app.app_context():
            return {'Authorization': 'Bearer ' + create_access_token(identity=str(user_id))}

    # Makes a tournament with its bracket and registers the given players into it.
    # started=True puts the start time in the past.
    def make_tournament(self, host_id, player_cap, players=(), started=False):
        offset = datetime.timedelta(hours=-1 if started else 24)
        start = (datetime.datetime.now() + offset).strftime(backend.TIME_FORMAT)
        with self.connect() as connection:
            cursor = connection.cursor()
            cursor.execute('''
                INSERT INTO Tournament (host_user_id, title, game, skill_level, start_time, deadline, player_cap)
                VALUES (?, 'Test', 'Chess', 'Beginner', ?, ?, ?)
            ''', (host_id, start, start, player_cap))
            tournament_id = cursor.lastrowid
            backend.create_matches(cursor, tournament_id, player_cap)
            for user_id in players:
                cursor.execute("INSERT INTO Participants VALUES (?, ?, 'registered', ?)", (tournament_id, user_id, start))
                backend.add_to_match(cursor, user_id, tournament_id)
        return tournament_id

    def matches(self, tournament_id):
        with self.connect() as connection:
            rows = connection.execute('SELECT * FROM Matches WHERE tournament_id = ? ORDER BY match_number', (tournament_id,)).fetchall()
        return [dict(row) for row in rows]

    def playable_match(self, tournament_id):
        return next(m for m in self.matches(tournament_id) if m['winner_id'] is None and m['player_1_id'] and m['player_2_id'])


class BracketTests(BackendTestCase):
    # Every allowed player cap should give a bracket where everyone gets exactly one starting spot
    # and every match is fed by exactly the right number of earlier matches.
    def test_bracket_shape_for_every_player_cap(self):
        host = self.make_user('host')
        for cap in range(backend.MIN_PLAYER_CAP, backend.MAX_PLAYER_CAP + 1):
            with self.subTest(player_cap=cap):
                players = list(range(1000, 1000 + cap))
                tournament_id = self.make_tournament(host, cap)
                with self.connect() as connection:
                    cursor = connection.cursor()
                    for user_id in players:
                        backend.add_to_match(cursor, user_id, tournament_id)
                matches = self.matches(tournament_id)

                self.assertEqual(len(matches), cap - 1)
                self.assertEqual([m['match_number'] for m in matches], list(range(1, cap)))
                self.assertEqual(len([m for m in matches if m['next_match'] is None]), 1)

                placed = [p for m in matches for p in (m['player_1_id'], m['player_2_id']) if p]
                self.assertEqual(sorted(placed), players)

                feeders = {}
                for m in matches:
                    if m['next_match'] is not None:
                        feeders[m['next_match']] = feeders.get(m['next_match'], 0) + 1
                for m in matches:
                    self.assertEqual(feeders.get(m['match_number'], 0) + m['accepts_registered'], 2)


class DeclareWinnerTests(BackendTestCase):
    def setUp(self):
        super().setUp()
        self.host = self.make_user('host')
        self.players = [self.make_user('player' + str(i)) for i in range(4)]
        self.tournament = self.make_tournament(self.host, 4, self.players, started=True)

    def declare(self, match_number, user_id, as_user=None):
        return self.client.post(f'/api/declare_winner/{self.tournament}/{match_number}/{user_id}',
                                headers=self.auth(as_user or self.host))

    def test_winner_moves_to_next_match(self):
        match = self.playable_match(self.tournament)
        response = self.declare(match['match_number'], match['player_1_id'])
        self.assertEqual(response.status_code, 200)

        next_match = next(m for m in self.matches(self.tournament) if m['match_number'] == match['next_match'])
        self.assertIn(match['player_1_id'], (next_match['player_1_id'], next_match['player_2_id']))

    def test_get_is_not_allowed(self):
        match = self.playable_match(self.tournament)
        response = self.client.get(f"/api/declare_winner/{self.tournament}/{match['match_number']}/{match['player_1_id']}",
                                   headers=self.auth(self.host))
        self.assertEqual(response.status_code, 405)

    def test_only_host_can_declare(self):
        match = self.playable_match(self.tournament)
        self.assertEqual(self.declare(match['match_number'], match['player_1_id'], as_user=self.players[0]).status_code, 403)

    def test_winner_must_be_in_the_match(self):
        match = self.playable_match(self.tournament)
        outsider = next(p for p in self.players if p not in (match['player_1_id'], match['player_2_id']))
        self.assertEqual(self.declare(match['match_number'], outsider).status_code, 400)

    def test_match_can_only_be_decided_once(self):
        match = self.playable_match(self.tournament)
        self.declare(match['match_number'], match['player_1_id'])
        self.assertEqual(self.declare(match['match_number'], match['player_2_id']).status_code, 409)

    def test_not_before_start(self):
        upcoming = self.make_tournament(self.host, 2, self.players[:2])
        response = self.client.post(f'/api/declare_winner/{upcoming}/1/{self.players[0]}', headers=self.auth(self.host))
        self.assertEqual(response.status_code, 400)


class StandingsTests(BackendTestCase):
    def setUp(self):
        super().setUp()
        self.host = self.make_user('host')
        self.players = [self.make_user('player' + str(i)) for i in range(5)]

    def standings(self, tournament_id):
        return self.client.get(f'/api/get_standings/{tournament_id}').get_json()

    def test_upcoming(self):
        tournament_id = self.make_tournament(self.host, 5, self.players)
        self.assertEqual(self.standings(tournament_id)['status'], 'upcoming')

    def test_missing_tournament(self):
        self.assertEqual(self.client.get('/api/get_standings/999').status_code, 404)

    def test_play_to_completion(self):
        tournament_id = self.make_tournament(self.host, 5, self.players, started=True)
        self.assertEqual(self.standings(tournament_id)['status'], 'in_progress')

        # Player 1 of every match wins until the final is decided
        while True:
            match = next((m for m in self.matches(tournament_id)
                          if m['winner_id'] is None and m['player_1_id'] and m['player_2_id']), None)
            if match is None:
                break
            self.client.post(f"/api/declare_winner/{tournament_id}/{match['match_number']}/{match['player_1_id']}",
                             headers=self.auth(self.host))

        result = self.standings(tournament_id)
        final = next(m for m in self.matches(tournament_id) if m['next_match'] is None)
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['champion']['user_id'], final['winner_id'])

        # Champion first, then later knockouts before earlier ones
        standings = result['standings']
        self.assertEqual(len(standings), 5)
        self.assertEqual(standings[0]['user_id'], final['winner_id'])
        rounds = [p['eliminated_round'] for p in standings[1:]]
        self.assertEqual(rounds, sorted(rounds, reverse=True))


def form_time(hours_from_now):
    return (datetime.datetime.now() + datetime.timedelta(hours=hours_from_now)).strftime('%Y-%m-%dT%H:%M')


# The server side of the Phase 4 test case matrix, one test per case (TC-XX).
# Cases that are only about what the page shows (button text, greyed out buttons) are checked in the browser instead.
class PhaseFourMatrixTests(BackendTestCase):
    def setUp(self):
        super().setUp()
        self.host = self.make_user('host')

    def tournament_form(self, **changes):
        form = {'title': 'Friday Chess', 'game': 'Chess', 'skill_level': 'Beginner', 'player_cap': '2',
                'start_time': form_time(48), 'deadline': form_time(24)}
        form.update(changes)
        return form

    def create(self, **changes):
        return self.client.post('/api/create_tournament', data=self.tournament_form(**changes), headers=self.auth(self.host))

    # A tournament that starts in start_hours, with registration closing in deadline_hours
    def open_tournament(self, player_cap, start_hours=48, deadline_hours=24):
        start = (datetime.datetime.now() + datetime.timedelta(hours=start_hours)).strftime(backend.TIME_FORMAT)
        deadline = (datetime.datetime.now() + datetime.timedelta(hours=deadline_hours)).strftime(backend.TIME_FORMAT)
        with self.connect() as connection:
            cursor = connection.cursor()
            cursor.execute('''
                INSERT INTO Tournament (host_user_id, title, game, skill_level, start_time, deadline, player_cap)
                VALUES (?, 'Test', 'Chess', 'Beginner', ?, ?, ?)
            ''', (self.host, start, deadline, player_cap))
            tournament_id = cursor.lastrowid
            backend.create_matches(cursor, tournament_id, player_cap)
        return tournament_id

    def register(self, tournament_id, user_id):
        return self.client.post(f'/api/register/{tournament_id}', headers=self.auth(user_id))

    def tournament(self, tournament_id):
        return self.client.get(f'/api/get_tournament/{tournament_id}').get_json()

    def test_tc01_login_valid(self):
        self.client.post('/api/signup', data={'username': 'alice', 'password': 'secret1'})
        result = self.client.post('/api/login', data={'username': 'alice', 'password': 'secret1'}).get_json()
        self.assertTrue(result['success'])
        self.assertIn('access_token', result)

    def test_tc02_login_wrong_password(self):
        self.client.post('/api/signup', data={'username': 'alice', 'password': 'secret1'})
        result = self.client.post('/api/login', data={'username': 'alice', 'password': 'wrong'}).get_json()
        self.assertFalse(result['success'])
        self.assertEqual(result['msg'], 'Invalid username or password.')
        self.assertNotIn('access_token', result)

    def test_tc03_signup_existing_username(self):
        self.client.post('/api/signup', data={'username': 'alice', 'password': 'secret1'})
        result = self.client.post('/api/signup', data={'username': 'alice', 'password': 'other'}).get_json()
        self.assertEqual(result['msg'], 'Username is already taken.')
        with self.connect() as connection:
            count = connection.execute("SELECT COUNT(*) FROM Users WHERE username = 'alice'").fetchone()[0]
        self.assertEqual(count, 1)

    def test_tc04_create_valid(self):
        response = self.create()
        self.assertEqual(response.status_code, 201)
        tournament = self.tournament(response.get_json()['tournament_id'])
        self.assertEqual((tournament['registered_count'], tournament['player_cap']), (0, 2))

    def test_tc05_required_fields(self):
        response = self.create(title='')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['msg'], 'Title is required.')

    def test_tc06_deadline_after_start(self):
        response = self.create(deadline=form_time(72))
        self.assertEqual(response.get_json()['msg'], 'Registration deadline must be before the start time.')

    def test_tc07_bad_player_cap(self):
        self.assertEqual(self.create(player_cap='1').get_json()['msg'], 'Player cap must be between 2 and 256')
        self.assertEqual(self.create(player_cap='abc').get_json()['msg'], 'Player cap must be a whole number.')

    def test_tc08_start_in_past(self):
        response = self.create(start_time=form_time(-24), deadline=form_time(-48))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['msg'], 'Start time must be in the future.')

    def test_tc09_create_not_logged_in(self):
        response = self.client.post('/api/create_tournament', data=self.tournament_form())
        self.assertEqual(response.status_code, 401)
        with self.connect() as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM Tournament').fetchone()[0], 0)

    def test_tc10_register_open_slot(self):
        tournament_id = self.open_tournament(2)
        result = self.register(tournament_id, self.make_user('p1')).get_json()
        self.assertEqual(result['status'], 'registered')
        self.assertEqual(self.tournament(tournament_id)['registered_count'], 1)

    def test_tc11_register_full_goes_to_waitlist(self):
        tournament_id = self.open_tournament(2)
        self.register(tournament_id, self.make_user('p1'))
        self.register(tournament_id, self.make_user('p2'))
        result = self.register(tournament_id, self.make_user('p3')).get_json()
        self.assertEqual((result['status'], result['position']), ('waitlisted', 1))
        self.assertEqual(self.tournament(tournament_id)['waitlist_count'], 1)

    def test_tc12_withdraw_promotes_waitlist(self):
        tournament_id = self.open_tournament(2)
        p1, p2, p3 = self.make_user('p1'), self.make_user('p2'), self.make_user('p3')
        for user_id in (p1, p2, p3):
            self.register(tournament_id, user_id)

        result = self.client.post(f'/api/withdraw/{tournament_id}', headers=self.auth(p1)).get_json()
        self.assertEqual(result['promoted'], 1)
        with self.connect() as connection:
            statuses = dict(connection.execute('SELECT user_id, status FROM Participants WHERE tournament_id = ?', (tournament_id,)).fetchall())
        self.assertEqual(statuses, {p1: 'withdrawn', p2: 'registered', p3: 'registered'})

    def test_tc13_withdraw_after_cutoff(self):
        tournament_id = self.open_tournament(2, start_hours=1, deadline_hours=0.5)
        player = self.make_user('p1')
        self.register(tournament_id, player)
        response = self.client.post(f'/api/withdraw/{tournament_id}', headers=self.auth(player))
        self.assertEqual(response.get_json()['msg'], 'Withdrawals close 2 hours before the tournament starts.')

    def test_tc14_register_after_deadline(self):
        tournament_id = self.open_tournament(2, start_hours=48, deadline_hours=-1)
        response = self.register(tournament_id, self.make_user('p1'))
        self.assertEqual(response.get_json()['msg'], 'Registration for this tournament has closed.')

    def test_tc15_register_twice(self):
        tournament_id = self.open_tournament(2)
        player = self.make_user('p1')
        self.register(tournament_id, player)
        response = self.register(tournament_id, player)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['msg'], 'You are already signed up for this tournament.')

    def test_tc16_more_players_than_spots(self):
        tournament_id = self.open_tournament(3)
        results = [self.register(tournament_id, self.make_user('p' + str(i))).get_json() for i in range(6)]
        self.assertEqual([r['status'] for r in results], ['registered'] * 3 + ['waitlisted'] * 3)
        self.assertEqual([r['position'] for r in results[3:]], [1, 2, 3])

    def test_tc17_host_cannot_join_own(self):
        tournament_id = self.open_tournament(2)
        self.assertEqual(self.register(tournament_id, self.host).get_json()['msg'], 'Cannot join tournament you own.')

    def test_tc18_search_and_filter(self):
        self.create(title='Friday Chess', game='Chess')
        self.create(title='Saturday Smash', game='Smash')
        titles = lambda query: [t['title'] for t in self.client.get('/api/get_tournaments/1' + query).get_json()]
        self.assertEqual(titles('?search=friday'), ['Friday Chess'])
        self.assertEqual(titles('?game=smash'), ['Saturday Smash'])
        self.assertEqual(titles('?search=friday&game=smash'), [])

    def test_tc20_sort_and_open_spots(self):
        later = self.create(title='Later', start_time=form_time(96), deadline=form_time(72)).get_json()['tournament_id']
        self.create(title='Sooner')
        newest = self.create(title='Newest', start_time=form_time(200), deadline=form_time(100))
        titles = lambda query: [t['title'] for t in self.client.get('/api/get_tournaments/1' + query).get_json()]
        self.assertEqual(titles('?sort=start'), ['Sooner', 'Later', 'Newest'])
        self.assertEqual(titles('?sort=newest'), ['Newest', 'Sooner', 'Later'])

        # Fill "Later" (cap 2) so it drops out of the open spots filter
        self.register(later, self.make_user('p1'))
        self.register(later, self.make_user('p2'))
        self.assertNotIn('Later', titles('?has_spots=true'))

    def test_tc21_dashboard_lists_in_order(self):
        tournament_id = self.open_tournament(2)
        names = ['p1', 'p2', 'p3', 'p4']
        for name in names:
            self.register(tournament_id, self.make_user(name))
        participants = self.client.get(f'/api/get_dashboard_data/{tournament_id}', headers=self.auth(self.host)).get_json()['participants']
        self.assertEqual([p['username'] for p in participants], names)
        self.assertEqual([p['status'] for p in participants], ['registered', 'registered', 'waitlisted', 'waitlisted'])

    def test_tc25_cap_below_registered(self):
        tournament_id = self.create(player_cap='4').get_json()['tournament_id']
        for name in ('p1', 'p2', 'p3'):
            self.register(tournament_id, self.make_user(name))
        response = self.client.post(f'/api/edit_tournament/{tournament_id}', data=self.tournament_form(player_cap='2'),
                                    headers=self.auth(self.host))
        self.assertEqual(response.get_json()['msg'], "Player cap can't be lower than the 3 players already registered.")
        self.assertEqual(self.tournament(tournament_id)['player_cap'], 4)


class BracketPageTests(BackendTestCase):
    def test_bracket_has_names_and_round_names(self):
        host = self.make_user('host')
        players = [self.make_user('player' + str(i)) for i in range(5)]
        tournament_id = self.make_tournament(host, 5, players, started=True)

        match = self.playable_match(tournament_id)
        self.client.post(f"/api/declare_winner/{tournament_id}/{match['match_number']}/{match['player_1_id']}", headers=self.auth(host))

        response = self.client.get(f'/api/get_bracket/{tournament_id}')
        self.assertEqual(response.status_code, 200)
        data = response.get_json()

        self.assertEqual(data['tournament']['player_cap'], 5)
        self.assertNotIn('host_user_id', data['tournament'])
        self.assertEqual(len(data['matches']), 4)
        self.assertEqual([m['round_name'] for m in data['matches']], ['Round 1', 'Semifinal', 'Semifinal', 'Final'])

        decided = next(m for m in data['matches'] if m['match_number'] == match['match_number'])
        self.assertEqual(decided['player_1_name'], decided['winner_name'])
        self.assertIsNotNone(decided['player_2_name'])

    def test_missing_tournament(self):
        self.assertEqual(self.client.get('/api/get_bracket/999').status_code, 404)


class MyMatchTests(BackendTestCase):
    def setUp(self):
        super().setUp()
        self.host = self.make_user('host')
        self.players = [self.make_user('player' + str(i)) for i in range(4)]
        self.tournament = self.make_tournament(self.host, 4, self.players, started=True)

    def my_match(self, user_id):
        response = self.client.get(f'/api/my_match/{self.tournament}', headers=self.auth(user_id))
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def declare(self, match, winner_id):
        self.client.post(f"/api/declare_winner/{self.tournament}/{match['match_number']}/{winner_id}", headers=self.auth(self.host))

    def test_needs_login(self):
        self.assertEqual(self.client.get(f'/api/my_match/{self.tournament}').status_code, 401)

    def test_host_is_not_in_bracket(self):
        self.assertEqual(self.my_match(self.host)['state'], 'not_in_bracket')

    def test_first_match_shows_opponent(self):
        match = self.playable_match(self.tournament)
        result = self.my_match(match['player_1_id'])
        self.assertEqual(result['state'], 'playing')
        self.assertEqual(result['match_number'], match['match_number'])
        self.assertEqual(result['round_name'], 'Semifinal')
        self.assertEqual(result['opponent']['user_id'], match['player_2_id'])

    def test_full_run(self):
        first = self.playable_match(self.tournament)
        winner, loser = first['player_1_id'], first['player_2_id']
        self.declare(first, winner)

        self.assertEqual(self.my_match(loser)['state'], 'eliminated')
        self.assertEqual(self.my_match(loser)['opponent']['user_id'], winner)

        # The other semifinal isn't decided, so the winner is in the final without an opponent yet
        waiting = self.my_match(winner)
        self.assertEqual((waiting['state'], waiting['round_name']), ('waiting', 'Final'))

        other_semifinal = self.playable_match(self.tournament)
        self.declare(other_semifinal, other_semifinal['player_1_id'])
        self.assertEqual(self.my_match(winner)['state'], 'playing')

        self.declare(self.playable_match(self.tournament), winner)  # the final
        self.assertEqual(self.my_match(winner)['state'], 'champion')


class HostActionTests(BackendTestCase):
    def setUp(self):
        super().setUp()
        self.host = self.make_user('host')
        self.players = [self.make_user('player' + str(i)) for i in range(4)]

    def test_swap_only_changes_its_own_tournament(self):
        first = self.make_tournament(self.host, 4, self.players)
        second = self.make_tournament(self.host, 4, self.players)
        before = self.matches(second)

        response = self.client.post(f'/api/swap_participants/{first}/{self.players[0]}/{self.players[3]}',
                                    headers=self.auth(self.host))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.matches(second), before)

        placed = [p for m in self.matches(first) for p in (m['player_1_id'], m['player_2_id'])]
        self.assertLess(placed.index(self.players[3]), placed.index(self.players[0]))

    def test_remove_participant(self):
        tournament_id = self.make_tournament(self.host, 4, self.players)
        response = self.client.post(f'/api/remove_participant/{tournament_id}/{self.players[0]}', headers=self.auth(self.host))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.players[0], [p['user_id'] for p in response.get_json()['participants']])

    def test_remove_after_start_is_rejected(self):
        tournament_id = self.make_tournament(self.host, 4, self.players, started=True)
        response = self.client.post(f'/api/remove_participant/{tournament_id}/{self.players[0]}', headers=self.auth(self.host))
        self.assertEqual(response.status_code, 400)

    def test_dashboard_is_host_only(self):
        tournament_id = self.make_tournament(self.host, 4, self.players)
        self.assertEqual(self.client.get(f'/api/get_dashboard_data/{tournament_id}', headers=self.auth(self.players[0])).status_code, 404)
        self.assertEqual(self.client.get(f'/api/get_dashboard_data/{tournament_id}', headers=self.auth(self.host)).status_code, 200)


if __name__ == '__main__':
    unittest.main()
