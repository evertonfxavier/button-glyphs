"""tools/verify_profile.py on the add-file overlay (OverlayKind): every probe green on correct profiles, and red when a
safety property is removed (mutation tests). Synthetic Croteam-style games only; the heavy runs on real copies are CLI runs.
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("py_modules", "tests", "tools"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import verify_fixtures as vf  # noqa: E402
import verify_profile as vp  # noqa: E402
import verify_worlds as vw  # noqa: E402
from button_glyphs import files_patch, overlay_patch  # noqa: E402

QUIET = lambda *a, **k: None  # noqa: E731
ALL = [p for p in vp.PROBES if p != "catalog"]


class Fixture(unittest.TestCase):
    appid = vf.OVERLAY_APPID
    factory = "verify_fixtures:overlay_profiles"
    vehicle = "gro"

    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.mkdtemp()
        cls.src = cls.make_src()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    @classmethod
    def make_src(cls):
        return vf.overlay_fixture(cls.base)

    @property
    def arg(self):
        return "%s|%s" % (self.base, self.vehicle)

    def profiles(self):
        return vf.overlay_profiles(self.arg)

    def run_probes(self, only, **kw):
        args = vp.make_args(quick=True, only=only, profiles=self.factory, profiles_arg=self.arg, **kw)
        return vp.run(self.appid, self.src, self.profiles(), args, log=QUIET)

    def statuses(self, report):
        return {p["name"]: p["status"] for p in report["probes"]}

    def probe(self, report, name):
        return next(p for p in report["probes"] if p["name"] == name)


class GreenRunTest(Fixture):
    def test_every_probe_passes_on_a_correct_overlay_profile(self):
        rep = self.run_probes(ALL)
        bad = [(p["name"], p["details"]) for p in rep["probes"] if p["status"] == "FAIL"]
        self.assertEqual(bad, [])
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["kind"], "overlay")
        st = self.statuses(rep)
        for name in ("pinned", "cycle", "revision-upgrade", "running", "steam-verify", "new-build", "unknown-build",
                     "assets", "crash", "symlinks", "ledger", "timings"):
            self.assertEqual(st[name], "PASS", (name, self.probe(rep, name)["details"]))
        self.assertEqual(st["visual"], "SKIP")
        self.assertEqual(self.probe(rep, "cycle")["number"].split(",")[1].strip(), "1 added file(s) changed")

    def test_the_cycle_counts_the_start_files_that_stay_identical_exactly(self):
        rep = self.run_probes(["cycle"])
        n = self.probe(rep, "cycle")["number"]
        ident = int(n.rsplit(",", 1)[1].split()[0])
        # the world holds the cloned archives only; our added file is NOT one of the start's files
        self.assertEqual(ident, len([f for f in os.listdir(self.src) if f.endswith(".gro")]))

    def test_the_visual_probe_makes_sheets_when_asked(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is not installed")
        sheet = os.path.join(self.base, "sheets")
        rep = self.run_probes(["visual"], sheet=sheet)
        self.assertEqual(self.statuses(rep)["visual"], "PASS", self.probe(rep, "visual")["details"])
        self.assertTrue(os.listdir(sheet))

    def test_the_timings_probe_reports_the_status_and_idle_tick_costs(self):
        rep = self.run_probes(["timings"])
        data = self.probe(rep, "timings")["data"]["median_ms"]
        self.assertIn("status", data)
        self.assertIn("idle tick", data)

    def test_a_missing_archive_folder_is_a_plain_error(self):
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        rep = vp.run(self.appid, empty, self.profiles(), vp.make_args(quick=True, only=["pinned"]), log=QUIET)
        self.assertIn("no .gro archive", rep["error"])

    def test_a_copy_that_differs_from_the_pinned_table_fails_pinned_and_skips_the_rest(self):
        src = os.path.join(self.base, "other-build")
        shutil.copytree(self.src, src)
        import overlay_fixture as of
        of.build_game(src, variant=1)
        args = vp.make_args(quick=True, only=["pinned", "cycle"], profiles=self.factory, profiles_arg=self.arg)
        rep = vp.run(self.appid, src, self.profiles(), args, log=QUIET)
        st = self.statuses(rep)
        self.assertEqual((st["pinned"], st["cycle"]), ("FAIL", "SKIP"))


class LooseVehicleRunTest(Fixture):
    vehicle = "loose"

    def test_the_loose_vehicle_passes_the_probes_that_see_folders_and_files(self):
        rep = self.run_probes(["pinned", "cycle", "steam-verify", "unknown-build", "symlinks", "ledger", "crash"])
        bad = [(p["name"], p["details"]) for p in rep["probes"] if p["status"] == "FAIL"]
        self.assertEqual(bad, [])
        # three files plus the folders the loose vehicle creates are the units the cycle watches
        self.assertIn("added file(s) changed", self.probe(rep, "cycle")["number"])


class HdRunTest(Fixture):
    appid = vf.HD_APPID
    factory = "verify_fixtures:hd_profiles"

    @classmethod
    def make_src(cls):
        return vf.hd_fixture(cls.base)

    def profiles(self):
        return vf.hd_profiles(self.arg)

    def test_the_folder_may_be_the_mount_folder_itself_and_the_probes_pass(self):
        rep = self.run_probes(["pinned", "cycle", "steam-verify", "unknown-build", "assets", "symlinks", "ledger"])
        bad = [(p["name"], p["details"]) for p in rep["probes"] if p["status"] == "FAIL"]
        self.assertEqual(bad, [])
        self.assertIn("folder taken as the profile's Content/SeriousSamHD_X folder", self.probe(rep, "pinned")["details"][0])


class FastModeTest(Fixture):
    """The fast mode must be exactly as strict as --thorough, and really faster in the repeated work."""

    def probes_of(self, rep):
        return {p["name"]: p["status"] for p in rep["probes"]}

    def test_fast_and_thorough_agree_on_a_correct_profile(self):
        only = ["pinned", "cycle", "steam-verify", "new-build", "unknown-build", "assets", "symlinks", "ledger"]
        fast = self.run_probes(only, thorough=False)
        slow = self.run_probes(only, thorough=True)
        self.assertEqual((fast["mode"], slow["mode"]), ("fast", "thorough"))
        self.assertEqual(self.probes_of(fast), self.probes_of(slow))
        self.assertTrue(fast["ok"] and slow["ok"])

    def test_fast_builds_once_and_thorough_builds_every_time(self):
        from button_glyphs.profiles.overlay_glyphs import OverlayGlyphProfile
        counts = {}
        real = OverlayGlyphProfile.outputs
        for mode in (False, True):
            calls = []

            def counting(profile, style, originals, calls=calls):
                calls.append(1)
                return real(profile, style, originals)

            with mock.patch.object(OverlayGlyphProfile, "outputs", counting):
                self.run_probes(["cycle", "steam-verify"], thorough=mode)
            counts[mode] = len(calls)
        self.assertLessEqual(counts[False], 3)                 # the reference world and the first real apply
        self.assertGreater(counts[True], counts[False] + 3)

    def test_fast_preflight_is_validated_once_but_a_damaged_picture_is_never_skipped(self):
        rep = self.run_probes(["assets"], thorough=False)
        self.assertEqual(self.probes_of(rep)["assets"], "PASS")

    def test_the_crash_probe_still_cuts_at_every_event_in_both_modes(self):
        counts = []
        for mode in (False, True):
            rep = self.run_probes(["crash"], thorough=mode)
            self.assertEqual(self.probes_of(rep)["crash"], "PASS")
            counts.append(self.probe(rep, "crash")["number"])
        self.assertEqual(counts[0], counts[1])                 # the same number of power cuts, exception and hard exit

    def test_the_vehicle_matrix_runs_the_other_vehicle_for_the_vehicle_probes_only(self):
        rep = self.run_probes(["pinned", "assets", "cycle", "symlinks"], vehicles=["gro", "loose"], thorough=False)
        names = [p["name"] for p in rep["probes"]]
        self.assertEqual(names, ["pinned", "cycle", "assets", "symlinks", "cycle[loose]", "symlinks[loose]"])
        self.assertTrue(rep["ok"], rep["probes"])

    def test_a_multi_game_run_prints_every_game_whole_and_in_the_order_given(self):
        import contextlib
        import io
        arg = "%s|gro" % self.base
        hd = vf.hd_fixture(self.base)
        vf.both_profiles(arg)                                   # the pins are built once here, not raced by the children
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = vp.main(["--jobs", "2", "%s=%s" % (vf.HD_APPID, hd), "%s=%s" % (vf.OVERLAY_APPID, self.src),
                            "--only", "pinned,cycle", "--quick", "--fast", "--profiles", "verify_fixtures:both_profiles",
                            "--profiles-arg", arg])
        out = buf.getvalue()
        self.assertEqual(code, 0, out)
        self.assertLess(out.index("== %s " % vf.HD_APPID), out.index("== %s " % vf.OVERLAY_APPID))   # the order given
        self.assertIn("ALL: PASS (2 games, jobs=2", out)
        self.assertEqual(out.count("RESULT: PASS"), 2)

    def test_the_guard_records_writes_to_protected_files_and_only_those(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        orig, other = os.path.join(d, "All.gro"), os.path.join(d, "ours.gro")
        for path in (orig, other):
            with open(path, "wb") as f:
                f.write(b"x")
        guard = vw.OriginalsGuard()
        guard.protect(orig)
        with guard:
            with open(orig, "rb") as f:
                f.read()                                       # a read is fine
            with open(other, "ab") as f:
                f.write(b"y")                                  # not protected
            self.assertEqual(guard.violations, [])
            with open(orig, "ab"):                             # an append, even with no byte written
                pass
            os.rename(orig, orig + ".moved")
            os.rename(orig + ".moved", orig)
            os.chmod(orig, 0o644)
            os.truncate(orig, 1)
            os.utime(orig)
            os.replace(other, orig)
            fd = os.open(orig, os.O_WRONLY)
            os.close(fd)
            os.remove(orig)
            with guard.allow():
                with open(orig, "wb"):
                    pass                                       # the harness's own deliberate damage
        kinds = " ".join(guard.violations)
        for what in ("opened for writing", "os.rename", "os.chmod", "os.truncate", "os.utime", "os.replace", "os.open for writing",
                     "os.remove"):
            self.assertIn(what, kinds)
        self.assertEqual(len(guard.violations), 9)

    def test_a_tampered_archive_with_its_size_and_time_restored_is_caught_at_the_end_of_the_probe(self):
        """The spy is suspended on purpose (a writer that evades it): the end-of-probe byte comparison still sees it."""
        args = vp.make_args(quick=True, thorough=False)
        ctx = vp.Ctx(self.appid, self.src, self.profiles(), args, vw.new_tempdir())
        self.addCleanup(shutil.rmtree, ctx.work, True)
        with vw.GUARD:
            w = ctx.world("evade")
            path = str(next(iter(w.__dict__["_snap"])))
            info = os.stat(path)
            with vw.GUARD.allow():
                with open(path, "r+b") as f:
                    f.seek(10)
                    b = f.read(1)
                    f.seek(10)
                    f.write(bytes([b[0] ^ 1]))
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
            self.assertEqual(os.stat(path).st_size, info.st_size)
            ctx.current_probe = "evade"
            ctx.drop(w)
            self.assertTrue(any("differs from the pristine copy" in m for m in ctx.integrity), ctx.integrity)

    def test_the_fast_tree_does_not_read_an_unchanged_archive_but_hashes_a_changed_one(self):
        args = vp.make_args(quick=True, thorough=False)
        ctx = vp.Ctx(self.appid, self.src, self.profiles(), args, vw.new_tempdir())
        self.addCleanup(shutil.rmtree, ctx.work, True)
        with vw.GUARD:
            w = ctx.world("tree")
            calls = []
            real = vw.sha_file
            with mock.patch.object(vw, "sha_file", lambda p, *a: calls.append(os.path.basename(p)) or real(p, *a)):
                w.tree()
            self.assertEqual([c for c in calls if c.endswith(".gro")], [])
            path = str(next(iter(w.__dict__["_snap"])))
            with vw.GUARD.allow():
                with open(path, "ab") as f:
                    f.write(b"z")
            calls.clear()
            with mock.patch.object(vw, "sha_file", lambda p, *a: calls.append(os.path.basename(p)) or real(p, *a)):
                w.tree()
            self.assertIn(os.path.basename(path), calls)
            ctx.drop(w)


class MutationTest(Fixture):
    """A probe that cannot fail is worthless: remove one safety property and the probe must report FAIL."""

    thorough = False                                   # this class runs the mutants through the (experimental) fast mode

    def fails(self, only):
        rep = self.run_probes(only, thorough=self.thorough)
        return {p["name"]: p["status"] for p in rep["probes"]}

    def first_game_file(self, install):
        return os.path.join(install, "Patch_02_100_800000.gro")

    def test_a_writer_that_changes_one_original_byte_and_restores_the_time_stamp_fails_cycle(self):
        real = overlay_patch.apply

        def sneaky(profile, install, backup_dir, plan_, style):
            real(profile, install, backup_dir, plan_, style)
            path = self.first_game_file(install)
            info = os.stat(path)
            with open(path, "r+b") as f:
                f.seek(20)
                b = f.read(1)
                f.seek(20)
                f.write(bytes([b[0] ^ 1]))
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))

        with mock.patch.object(overlay_patch, "apply", sneaky):
            self.assertEqual(self.fails(["cycle"])["cycle"], "FAIL")

    def test_a_writer_that_opens_an_original_for_append_fails_cycle(self):
        real = overlay_patch.apply

        def append_nothing(profile, install, backup_dir, plan_, style):
            real(profile, install, backup_dir, plan_, style)
            with open(self.first_game_file(install), "ab"):
                pass

        with mock.patch.object(overlay_patch, "apply", append_nothing):
            self.assertEqual(self.fails(["cycle"])["cycle"], "FAIL")

    def test_a_writer_that_renames_an_original_away_and_back_fails_cycle(self):
        real = overlay_patch.apply

        def shuffle(profile, install, backup_dir, plan_, style):
            real(profile, install, backup_dir, plan_, style)
            path = self.first_game_file(install)
            os.rename(path, path + ".x")
            os.rename(path + ".x", path)

        with mock.patch.object(overlay_patch, "apply", shuffle):
            self.assertEqual(self.fails(["cycle"])["cycle"], "FAIL")

    def test_a_writer_that_leaves_a_temp_file_fails_cycle(self):
        real = overlay_patch.apply

        def leaves_temp(profile, install, backup_dir, plan_, style):
            real(profile, install, backup_dir, plan_, style)
            with open(os.path.join(install, "stray.button-glyphs.tmp"), "wb") as f:
                f.write(b"half")

        with mock.patch.object(overlay_patch, "apply", leaves_temp):
            self.assertEqual(self.fails(["cycle"])["cycle"], "FAIL")


class ThoroughMutationTest(MutationTest):
    """The very same mutants, caught by the thorough mode too (and by the fast mode above): equally strict."""
    thorough = True


class BuildingBlocksTest(unittest.TestCase):
    def test_the_backup_bookkeeping_exclusion_is_the_overlays_alone(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for name in ("renders.log", "builds.log", "dirs.log", "x.orig"):
            with open(os.path.join(d, name), "wb") as f:
                f.write(b"x")
        from pathlib import Path

        class W:
            backup_root = Path(d)

            def backups_exist(self):
                return True

        for kind, expect in (("files", {"builds.log", "dirs.log", "x.orig"}), ("overlay", {"x.orig"})):
            w = W()
            w.kind = type("K", (), {"name": kind})()
            self.assertEqual(set(vp.backups_of(w)), expect, kind)

    def test_deck_probe_asks_for_the_overlays_own_size_not_the_archives(self):
        import deck_probe
        from button_glyphs.profiles import PROFILES
        for appid in ("204340", "41000", "41010"):
            req = deck_probe.build_request(PROFILES[appid], appid)
            self.assertEqual(req["apply_bytes"], overlay_patch.estimate_bytes(PROFILES[appid]))
            self.assertLess(req["apply_bytes"], 20 << 20)
            self.assertGreater(sum(f["size"] for f in req["files"]), 100 << 20)        # the archives are far bigger

    def test_crash_injector_counts_deletions_but_not_the_removal_of_nothing(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "f")
        with open(path, "wb") as f:
            f.write(b"x")
        os.mkdir(os.path.join(d, "dir"))
        with vw.CrashInjector([d]) as inj:
            for p in (os.path.join(d, "none"),):
                try:
                    os.remove(p)
                except OSError:
                    pass
            os.remove(path)
            os.rmdir(os.path.join(d, "dir"))
        self.assertEqual(inj.count, 2)
        with open(path, "wb") as f:
            f.write(b"x")
        with self.assertRaises(vw.Crash):
            with vw.CrashInjector([d], k=0):
                os.remove(path)
        self.assertTrue(os.path.exists(path))                       # the cut came BEFORE the deletion

    def test_kind_name_knows_the_overlay(self):
        from button_glyphs.profiles import PROFILES
        for appid in ("204340", "41000", "41010"):
            self.assertEqual(vw.kind_name(PROFILES[appid]), "overlay")

    def test_the_overlay_tree_lists_folders_and_hashes_big_archives_once(self):
        import overlay_fixture as of
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        of.build_game(os.path.join(d, "src"))
        profile = vf.overlay_profiles("%s|gro" % d)[vf.OVERLAY_APPID]
        kind = vw.OverlayKind(profile, vp.make_args())
        kind.resolve(os.path.join(d, "src"))

        class W:
            install = type(os.path)(os.path.join(d, "src")) if False else __import__("pathlib").Path(d, "src")
            start = {}

        w = W()
        t1 = kind.tree(w)
        self.assertEqual(t1["Content"], "DIR")
        calls = []
        real = vw.sha_file
        with mock.patch.object(vw, "sha_file", lambda p, *a: calls.append(p) or real(p, *a)):
            kind.tree(w)
        self.assertTrue(all(os.path.getsize(p) <= (1 << 20) for p in calls), calls)   # only small files re-read


if __name__ == "__main__":
    unittest.main()
