# mood_agent.py
# Works without the deprecated /v1/recommendations endpoint.
# - Finds mood playlists via Search
# - Gathers lots of tracks from top playlists
# - (Optional) creates/updates a playlist in your Spotify account
# - (Optional) tries to start playback on your active device

import os
from typing import List, Dict, Tuple
from dotenv import load_dotenv
import spotipy
from spotipy.oauth2 import SpotifyOAuth

load_dotenv()

# You can turn these on/off if you want auto playlist + playback
CREATE_PLAYLIST = True
START_PLAYBACK = False  # requires an active device

SCOPE = (
    "playlist-read-private "
    "playlist-modify-private "
    "playlist-modify-public "
    "user-read-playback-state "
    "user-modify-playback-state"
)

def make_client() -> spotipy.Spotify:
    return spotipy.Spotify(
        auth_manager=SpotifyOAuth(
            client_id=os.getenv("SPOTIPY_CLIENT_ID"),
            client_secret=os.getenv("SPOTIPY_CLIENT_SECRET"),
            redirect_uri=os.getenv("SPOTIPY_REDIRECT_URI"),
            scope=SCOPE
        )
    )

# Queries to find good editorial/user playlists for each mood
MOOD_PLAYLIST_QUERIES: Dict[str, List[str]] = {
    "happy": ["happy hits", "feel good", "good vibes", "upbeat pop"],
    "sad": ["sad songs", "sad acoustic", "tear jerker", "broken hearts"],
    "chill": ["lofi beats", "chill vibes", "chillout", "ambient chill"],
    "party": ["party hits", "dance party", "edm party", "club hits"],
    "focus": ["deep focus", "instrumental study", "piano study", "ambient study"],
}

def search_playlists(sp: spotipy.Spotify, queries: List[str], per_query: int = 3, market: str = "IN") -> List[Tuple[str,str,str]]:
    """Return [(name, id, external_url)] unique by playlist id."""
    seen = set()
    found = []
    for q in queries:
        try:
            res = sp.search(q=q, type="playlist", limit=per_query, market=market)
        except Exception as e:
            print(f"⚠️ Spotify search failed for query '{q}': {e}")
            continue

        for item in res.get("playlists", {}).get("items", []):
            if not item or "id" not in item:
                continue  # skip broken search results
            pid = item["id"]
            if pid in seen:
                continue
            seen.add(pid)
            found.append((item.get("name", "Unknown"), pid, item.get("external_urls", {}).get("spotify", "")))
    return found

def fetch_tracks_from_playlist(sp: spotipy.Spotify, playlist_id: str, max_tracks: int = 300) -> List[Tuple[str,str,str]]:
    """Return list of (track_uri, track_name, artists_str)."""
    tracks = []
    limit = 100
    offset = 0
    while offset < max_tracks:
        res = sp.playlist_items(
            playlist_id,
            limit=min(limit, max_tracks - offset),
            offset=offset,
            additional_types=("track",)
        )
        items = res.get("items", [])
        if not items:
            break
        for it in items:
            tr = it.get("track")
            if not tr or tr.get("is_local"):
                continue
            uri = tr.get("uri")
            name = tr.get("name")
            artists = ", ".join(a["name"] for a in tr.get("artists", []))
            if uri and name:
                tracks.append((uri, name, artists))
        offset += len(items)
        if res.get("next") is None:
            break
    return tracks

def gather_tracks_for_mood(sp: spotipy.Spotify, mood: str, target_count: int = 200) -> Tuple[List[str], List[str]]:
    """Return (track_uris, display_lines) for the mood."""
    queries = MOOD_PLAYLIST_QUERIES.get(mood.lower())
    if not queries:
        raise ValueError("Mood not recognized. Try: happy, sad, chill, party, focus.")

    playlists = search_playlists(sp, queries, per_query=3, market="IN")
    if not playlists:
        return [], []

    uris = []
    display = []
    seen = set()
    for name, pid, url in playlists:
        tracks = fetch_tracks_from_playlist(sp, pid, max_tracks=300)
        for uri, tname, artists in tracks:
            if uri in seen:
                continue
            seen.add(uri)
            uris.append(uri)
            display.append(f"{tname} — {artists}")
            if len(uris) >= target_count:
                break
        if len(uris) >= target_count:
            break
    return uris, display

def ensure_playlist(sp: spotipy.Spotify, mood: str) -> Tuple[str, str]:
    """Create (or reuse) a playlist named 'Mood — X (Auto)' and return (playlist_id, playlist_uri)."""
    me = sp.current_user()
    user_id = me["id"]
    target_name = f"Mood — {mood.capitalize()} (Auto)"

    # Try to find existing
    playlists = sp.current_user_playlists(limit=50)
    while True:
        for pl in playlists.get("items", []):
            if pl["name"] == target_name:
                return pl["id"], pl["uri"]
        if playlists.get("next"):
            playlists = sp.next(playlists)
        else:
            break

    pl = sp.user_playlist_create(user=user_id, name=target_name, public=False, description="Auto-generated by MusicRecommendationAgent")
    return pl["id"], pl["uri"]

def replace_playlist_tracks(sp: spotipy.Spotify, playlist_id: str, uris: List[str]):
    """Replace playlist items with uris (in batches of 100)."""
    # First replace with the first batch, then add the rest
    first_batch = uris[:100]
    sp.playlist_replace_items(playlist_id, first_batch)
    i = 100
    while i < len(uris):
        sp.playlist_add_items(playlist_id, uris[i:i+100])
        i += 100

def maybe_start_playback(sp: spotipy.Spotify, playlist_uri: str):
    try:
        devices = sp.devices().get("devices", [])
        active = next((d for d in devices if d.get("is_active")), None)
        device_id = (active or devices[0])["id"] if devices else None
        if device_id:
            sp.start_playback(device_id=device_id, context_uri=playlist_uri)
            print("\n▶️  Attempted to start playback on your active device.")
        else:
            print("\nNo active device found. Open the playlist on any Spotify client to play.")
    except Exception as e:
        print(f"\nCould not start playback automatically: {e}")

def run_mood_flow(mood: str):
    sp = make_client()

    uris, lines = gather_tracks_for_mood(sp, mood, target_count=200)
    if not uris:
        print("No songs found. Try a different mood.")
        return

    print("\n🎵 Sample of recommended songs:")
    for line in lines[:25]:
        print("-", line)
    if len(lines) > 25:
        print(f"... and {len(lines) - 25} more")

    if CREATE_PLAYLIST:
        pid, puri = ensure_playlist(sp, mood)
        replace_playlist_tracks(sp, pid, uris)
        pl = sp.playlist(pid, fields="external_urls")
        print(f"\n✅ Playlist ready: {pl['external_urls']['spotify']}")
        if START_PLAYBACK:
            maybe_start_playback(sp, puri)

if __name__ == "__main__":
    mood = input("Enter your mood (happy, sad, chill, party, focus): ").strip()
    run_mood_flow(mood)
