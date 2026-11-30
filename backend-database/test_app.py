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
