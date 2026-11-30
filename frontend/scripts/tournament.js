// Loads a single tournament using the id in the url (tournament.html?id=3) and shows all of it's data
function loadTournament() {
    const params = new URLSearchParams(window.location.search)
    const id = params.get('id')
    const details = document.getElementById('tournament-details')

    // Registering or withdrawing reloads this page's data, which can change the player's match
    loadMyMatch()

    const tournamentRequest = fetch(API_URL + '/api/get_tournament/' + id)
    .then(response => {
        // Backend sends a 404 if the tournament doesn't exist
        if (!response.ok) {
            throw new Error('Tournament not found')
        }
        return response.json()
    })
    Promise.all([tournamentRequest, getMyRegistrations()])
    .then(([tournament, registrations]) => {
        // Update page name
        document.title = tournament.title

        // Clear old content, since this also runs again after registering or withdrawing
        details.replaceChildren()
        document.getElementById('tournament-title').innerText = tournament.title

        // Description gets it's own paragraph above the other details
        const description = document.createElement('p')
        description.innerText = tournament.description || 'No description given.'
        details.appendChild(description)

        // Add a line for each fiend we want to show the user
        for (let category in FIELD_NAMES){
            details.appendChild(newField(category, tournament[category]))
        }

        // Player count, then register / withdraw buttons. After a change, reload this tournament.
        details.appendChild(newPlayerCount(tournament))
        authFetch('/api/get_id')
        .then(result => {
            details.appendChild(buildRegistrationArea(tournament, result.data.id, registrations[tournament.tournament_id], loadTournament))
        })
    })
    .catch(error => {
        document.getElementById('tournament-title').innerText = 'Tournament not found.'
        console.error(error)
    })
}

// Tells a logged in player where they are in the bracket: who they play next, or how their run ended
function loadMyMatch() {
    const id = new URLSearchParams(window.location.search).get('id')
    const section = document.getElementById('my-match')
    const text = document.getElementById('my-match-text')

    if (!isLoggedIn()) {
        section.hidden = true
        return
    }

    authFetch('/api/my_match/' + id)
    .then(result => {
        // Hidden for anyone not seated in the bracket (not signed up, waitlisted, or the host)
        if (!result.ok || result.data.state == 'not_in_bracket') {
            section.hidden = true
            return
        }

        const match = result.data
        if (match.state == 'playing') {
            text.innerText = match.round_name + ' (match ' + match.match_number + ') vs ' + match.opponent.username
        } else if (match.state == 'waiting') {
            text.innerText = match.round_name + ' (match ' + match.match_number + '), opponent not decided yet'
        } else if (match.state == 'eliminated') {
            text.innerText = 'Knocked out in the ' + match.round_name + ' by ' + match.opponent.username
        } else if (match.state == 'champion') {
            text.innerText = 'You won the tournament!'
        }
        section.hidden = false
    })
    .catch(error => console.error(error))
}

// Shows the champion and how far each player got, once the tournament has started
function loadStandings() {
    const id = new URLSearchParams(window.location.search).get('id')
    const section = document.getElementById('standings')
    const list = document.getElementById('standings-list')

    fetch(API_URL + '/api/get_standings/' + id)
    .then(response => response.ok ? response.json() : null)
    .then(data => {
        // Nothing to show before the tournament starts
        if (!data || data.status == 'upcoming') {
            section.hidden = true
            return
        }

        document.getElementById('standings-title').innerText =
            data.status == 'complete' ? 'Final Standings' : 'Standings (in progress)'

        list.replaceChildren()
        for (const player of data.standings) {
            let result = 'Still in'
            if (data.champion && player.user_id == data.champion.user_id) {
                result = 'Champion'
            } else if (player.eliminated_round) {
                result = 'Out in round ' + player.eliminated_round
            }

            const item = document.createElement('li')
            item.textContent = player.username + ': ' + result + ' (' + player.wins + (player.wins == 1 ? ' win)' : ' wins)')
            list.appendChild(item)
        }
        section.hidden = false
    })
    .catch(error => console.error(error))
}

// If we came from the tournament list, go back to the same page and filters the user had
const backLink = document.getElementById('back-link')
if (document.referrer.includes('index.html')) {
    backLink.href = document.referrer
}

window.onload = function() {
    loadTournament()
    loadStandings()
}
document.getElementById('bracket-link').onclick = function() {
    location.href = 'bracket.html?id=' + new URLSearchParams(window.location.search).get('id')
}
document.getElementById('back-link').onclick = function() {
    location.href = sessionStorage.getItem('last_page') || '/'
}

