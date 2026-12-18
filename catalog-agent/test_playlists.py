"""The playlist rule in agent.py. Run: python -m unittest discover -s catalog-agent"""

import time
import unittest

import agent

SECTION = {"title": "Music", "Location": [{"path": "/data/Music"}, {"path": "/data/Vocaloid"}, {"path": "/data/YouTube Music"}]}
OLD = int(time.time()) - 86400 * 3


def album(**kw):
    return {"ratingKey": "7", "type": "album", "title": "DOGMA", "parentTitle": "Various Artists", "guid": "local://7",
            "addedAt": OLD, "updatedAt": OLD, "librarySectionID": 1, "Genre": [{"tag": "Music"}], **kw}


def songs(*files):
    return [{"Media": [{"Part": [{"file": f}]}]} for f in files]


BAY = songs("/data/Vocaloid/Bay - Dandy’s world/a.mp3", "/data/Vocaloid/Bay - Dandy’s world/b.mp3")


class FakePlex:
    def __init__(self, full, tracks, fail_title=False):
        self.full, self.tracks, self.fail_title, self.puts = full, tracks, fail_title, []

    def get(self, path, **_):
        if path == "/identity":
            return {"machineIdentifier": "x"}
        return {"Metadata": self.tracks if path.endswith("/children") else [self.full]}

    def put(self, path, params):
        self.puts.append((path, params))
        if "title.value" in params:
            if self.fail_title:
                raise RuntimeError("no")
            self.full = {**self.full, "title": params["title.value"], "Field": [{"name": "title", "locked": True}]}


class Playlists(unittest.TestCase):
    def run_one(self, full, tracks=BAY, **kw):
        plex = FakePlex(full, tracks, **kw)
        agent.fix_playlist(plex, SECTION, full)
        return plex, plex.full

    def untouched(self, full, tracks=BAY):
        plex, out = self.run_one(full, tracks)
        self.assertEqual(plex.puts, [])
        self.assertEqual(out["title"], full["title"])

    def test_playlist_is_named_after_its_folder_and_labelled(self):
        plex, out = self.run_one(album())
        self.assertEqual(out["title"], "Bay - Dandy’s world")
        self.assertEqual(plex.puts[0][1]["genre[0].tag.tag"], "Playlist")
        self.assertFalse(any("genre[].tag.tag-" in p for _, p in plex.puts))  # its own genres stay
        self.assertEqual(plex.puts[-1][1]["title.locked"], 1)

    def test_once_done_it_is_left_alone(self):
        plex, out = self.run_one(album())
        n = len(plex.puts)
        agent.fix_playlist(plex, SECTION, out)
        self.assertEqual(len(plex.puts), n)

    def test_a_renamed_album_is_resent(self):
        # Plex's updatedAt doesn't change on a title edit, so the version has to say it changed.
        plex = FakePlex(album(), BAY)
        plex.all = lambda *_: [plex.full]
        sections, agent.sections = agent.sections, lambda _: [({**SECTION, "key": "1"}, "music", 9)]
        try:
            versions = [[v for _, v, _, _ in agent.PlexSource(plex).list()] for _ in range(2)]
        finally:
            agent.sections = sections
        self.assertEqual(versions, [[-1], [OLD]])

    def test_left_alone(self):
        self.untouched(album(guid="plex://album/123"))
        self.untouched(album(parentTitle="MF DOOM"))
        self.untouched(album(Field=[{"name": "title", "locked": True}]))
        self.untouched(album(addedAt=int(time.time())))

    def test_left_alone_by_folder(self):
        self.untouched(album(), songs("/data/Vocaloid/A/1.mp3", "/data/Vocaloid/B/2.mp3"))
        self.untouched(album(), songs("/data/Vocaloid/1.mp3", "/data/Vocaloid/2.mp3"))
        self.untouched(album(), songs("/data/YouTube Music/Comp/CD 1/1.mp3"))
        self.untouched(album(title="R&Emo: Vol. 2"), songs("/data/YouTube Music/R&Emo Vol. 2/1.mp3"))
        # A real soundtrack in the ordinary music folder keeps its title.
        self.untouched(album(title="Sing Street (Original Motion Picture Soundtrack)"), songs("/data/Music/Sing Street/1.mp3"))
        self.untouched(album(), [])

    def test_locked_genres_are_kept(self):
        plex, out = self.run_one(album(Field=[{"name": "genre", "locked": True}]))
        self.assertFalse(any("genre.locked" in p for _, p in plex.puts))
        self.assertEqual(out["title"], "Bay - Dandy’s world")

    def test_a_failure_does_not_stop_the_run(self):
        _, out = self.run_one(album(), fail_title=True)
        self.assertEqual(out["title"], "DOGMA")


if __name__ == "__main__":
    unittest.main()
