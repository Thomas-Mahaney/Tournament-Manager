// Draws a read-only bracket for any tournament (bracket.html?id=3).
// Uses the same layout and styles as the host dashboard, without any of the host buttons.

const headers = document.getElementById('round-headers')
const columns = document.getElementById('round-columns')

// Makes one match box: a heading and both players, with the winner in bold.
// The logged in player's own name is highlighted so they can find themselves.
function newMatchBox(match, my_id) {
    const box = document.createElement('div')
    box.className = 'match'

    const title = document.createElement('h3')
    title.textContent = 'Match ' + match.match_number
    box.appendChild(title)

    for (const slot of [1, 2]) {
        const player = document.createElement('p')
        const player_id = match['player_' + slot + '_id']
        player.textContent = match['player_' + slot + '_name'] || 'TBD'

        if (player_id && player_id == match.winner_id) {
            player.style.fontWeight = 'bold'
        }
        if (player_id && player_id == my_id) {
            player.classList.add('me')
        }
        box.appendChild(player)
    }
    return box
}

// Invisible box used to keep the first round lined up when there are byes (same trick as the dashboard)
function newSpacerBox() {
    const box = newMatchBox({ match_number: 0 }, null)
    box.style.visibility = 'hidden'
    return box
}

function drawBracket(data, my_id) {
    const matches = data.matches
    if (matches.length == 0) {
        showMessage('This tournament has no bracket yet.')
        return
    }

    // One column per round, in round order
    const rounds = {}
    for (const match of matches) {
        if (!rounds[match.round_number]) {
            rounds[match.round_number] = { name: match.round_name, matches: [] }
        }
        rounds[match.round_number].matches.push(match)
    }

    const round_numbers = Object.keys(rounds).map(Number).sort((a, b) => a - b)
    for (const round_number of round_numbers) {
        const round = rounds[round_number]

        const header = document.createElement('th')
        header.textContent = round.name
        headers.appendChild(header)

        const column = document.createElement('td')
        column.className = 'round'
        for (const match of round.matches) {
            column.appendChild(newMatchBox(match, my_id))
        }

        // A full first round would have half of the next power of 2 matches. Fill the gaps from byes.
        if (round_number == 1) {
            const full_round = (2 ** Math.ceil(Math.log2(data.tournament.player_cap))) / 2
            for (let i = round.matches.length; i < full_round; i++) {
                column.appendChild(newSpacerBox())
            }
        }
        columns.appendChild(column)
    }

    // Champion column at the end, filled once the final has a winner
    const final = matches.find(match => match.next_match === null)
    const header = document.createElement('th')
    header.textContent = 'Winner'
    headers.appendChild(header)

    const column = document.createElement('td')
    const champion = document.createElement('div')
    champion.className = 'match'
    champion.id = 'tourney-winner'
    champion.textContent = (final && final.winner_name) || 'TBD'
    column.appendChild(champion)
    columns.appendChild(column)

    document.getElementById('bracket').hidden = false
}

function showMessage(text) {
    const message = document.getElementById('bracket-message')
    message.textContent = text
    message.hidden = false
}

function loadBracket() {
    const id = new URLSearchParams(window.location.search).get('id')

    const bracketRequest = fetch(API_URL + '/api/get_bracket/' + id)
    .then(response => {
        if (!response.ok) {
            throw new Error('Tournament not found')
        }
        return response.json()
    })

    // Only ask who the user is if they're logged in. Logged out users just see the bracket.
    const idRequest = isLoggedIn()
        ? authFetch('/api/get_id').then(result => result.ok ? result.data.id : null)
        : Promise.resolve(null)

    Promise.all([bracketRequest, idRequest])
    .then(([data, my_id]) => {
        document.title = data.tournament.title + ' Bracket'
        document.getElementById('tournament-title').textContent = data.tournament.title
        document.getElementById('start-time').textContent = 'Starts: ' + formatValue('start_time', data.tournament.start_time)
        drawBracket(data, my_id)
    })
    .catch(error => {
        document.getElementById('tournament-title').textContent = 'Tournament not found.'
        console.error(error)
    })
}

window.onload = loadBracket

// Back to the tournament this bracket belongs to
document.getElementById('back').onclick = function() {
    location.href = 'tournament.html?id=' + new URLSearchParams(window.location.search).get('id')
}
