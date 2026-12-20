using System;
using System.IO;
using System.Linq;
using Desktop.V1;

static class ContractCheck
{
    static void Expect(bool condition, string label) {
        if (!condition) throw new InvalidDataException(label);
    }
    static Description Host(string stream) {
        return new Description { api_version=1, library_version=9, stream_id=stream, selection_unit="utf16" };
    }
    static Reply Message(Snapshot page, string scope, long sequence, string revision, string kind,
                         string stream="first") {
        var cursor = new Cursor { stream_id=stream, scope_id=scope, sequence=sequence, revision=revision };
        return new Reply {
            api_version=1, operation=kind=="snapshot" ? "snapshot" : "events", book_id=page.book,
            data=new Frame { kind=kind, cursor=cursor, run_id=page.run_id,
                             snapshot=kind=="unchanged" ? null : page }
        };
    }
    static void Fixtures(Snapshot a, Snapshot b) {
        a.Validate();
        b.Validate();
        Expect(a.book == b.book && a.chapter_id == b.chapter_id && a.paragraphs.Length == 3 &&
               a.paragraphs.Select(p => p.id).SequenceEqual(b.paragraphs.Select(p => p.id)), "identity");
        var middle = a.paragraphs[1];
        var outside = new[] { a.paragraphs[0].id, a.paragraphs[2].id };
        Expect(a.scope.complete && a.scope.paragraph_ids.Single() == middle.id && middle.saved &&
               a.missing.SequenceEqual(outside) && a.counts.selected_units == 0 &&
               !a.units.Single().actions.edit.enabled && a.receipts.Any(r => r.partial &&
                    r.request == middle.partial_request && r.blocks.Contains(middle.block)), "partial");
        var unit = b.units.Single();
        Expect(b.scope.paragraph_ids.SequenceEqual(outside) && b.missing.Length == 0 &&
               unit.selected != null && unit.version > a.units.Single().version && unit.actions.edit.enabled &&
               !unit.actions.confirm.enabled && unit.actions.confirm.reason == "partial_scope" &&
               b.receipts.Any(r => r.revision == unit.selected && r.state == "received") &&
               unit.checks.audit.state == "not_required" && unit.checks.recheck.state == "not_required" &&
               !unit.@checked && unit.finalization == "none", "filled");
    }
    static void AwaitingSelection(Snapshot page) {
        var p = page.paragraphs.Single(row => row.in_scope);
        Expect(p.saved && p.draft_action == "reuse", "previously saved paragraph");
        p.alignment = "candidate";
        page.units.Single().candidate_basis = "receipt";
        page.scope.complete = false;
        page.Validate();
        page.scope.complete = true;
        try { page.Validate(); throw new Exception("unselected candidate counted as complete"); }
        catch (InvalidDataException) { }
    }
    static void Ordering(Snapshot a, Snapshot b) {
        var client = new Reader();
        var incompatible = Host("first");
        incompatible.library_version = 8;
        try { client.Connect(incompatible); throw new Exception("library version accepted"); }
        catch (InvalidDataException) { }
        client.Connect(Host("first"));
        client.Bind(a.book, "middle", a.run_id);
        long first = client.Generation;
        var start = Message(a, "middle", 1, "r1", "snapshot");
        start.api_version = 2;
        try { client.Receive(first, start); throw new Exception("API version accepted"); }
        catch (InvalidDataException) { }
        start.api_version = 1;
        Expect(client.Receive(first, start) == Result.Applied, "initial");
        var heartbeat = Message(a, "middle", 5, "r2", "unchanged");
        Expect(client.Receive(first, heartbeat) == Result.NeedSnapshot && client.Position.sequence == 1,
               "unchanged must not skip changed");
        var changed = Message(a, "middle", 4, "r2", "changed");
        Expect(client.Receive(first, changed) == Result.Applied &&
               client.Receive(first, changed) == Result.Ignored &&
               client.Receive(first, heartbeat) == Result.Applied &&
               client.Receive(first, start) == Result.Ignored && client.Position.sequence == 5, "ordering");
        client.Bind(b.book, "outside", b.run_id);
        long next = client.Generation;
        var late = Message(a, "middle", 20, "late", "resync");
        Expect(client.Page == null && client.Receive(next, late) == Result.Ignored &&
               client.Receive(next, Message(b, "outside", 6, "r3", "resync")) == Result.Applied &&
               client.Page == b, "scope");
        client.Bind(a.book, "middle", a.run_id);
        Expect(client.Receive(first, late) == Result.Ignored, "old query after A-B-A");
        var reconnect = Message(a, "middle", 1, "new", "resync", "second");
        Expect(client.Receive(client.Generation, reconnect) == Result.Ignored, "unsolicited stream");
        client.Connect(Host("second"));
        client.Bind(a.book, "middle", a.run_id);
        Expect(client.Receive(client.Generation, reconnect) == Result.Applied &&
               client.Receive(client.Generation, late) == Result.Ignored &&
               client.Position.stream_id == "second", "reconnect");
    }
    static int Main(string[] args) {
        try {
            if (args.Length < 2 || args.Length > 4)
                throw new ArgumentException("ContractCheck partial.json filled.json [frame.json [describe.json]]");
            var a = Json.Read<Snapshot>(args[0]);
            var b = Json.Read<Snapshot>(args[1]);
            Fixtures(a,b);
            AwaitingSelection(Json.Read<Snapshot>(args[0]));
            Ordering(a,b);
            Console.WriteLine("PASS partial=1/3 filled=3/3 versions scope ordering heartbeat reconnect");
            if (args.Length > 2) {
                var reply = Json.Read<Reply>(args[2]);
                var cursor = reply.data.cursor;
                var client = new Reader();
                client.Connect(args.Length == 4 ? Json.Read<Description>(args[3]) : Host(cursor.stream_id));
                client.Bind(reply.book_id, cursor.scope_id, reply.data.run_id);
                Expect(client.Receive(client.Generation, reply) == Result.Applied, "Expected initial snapshot or resync");
                Console.WriteLine("PASS frame={0} saved={1}/{2} describe={3}", reply.data.kind,
                    client.Page.counts.saved_paragraphs, client.Page.counts.paragraphs,
                    args.Length == 4 ? "file" : "synthetic");
            }
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine("FAIL " + ex.Message);
            return 1;
        }
    }
}
