using System;
using System.IO;
using System.Linq;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;

namespace Desktop.V1
{
    // DataContractJsonSerializer reads the public fields by their wire names.
    // The reader only projects desktop fields, never a writable library model.
    public static class Json
    {
        public static T Read<T>(string path) {
            using (var stream = File.OpenRead(path))
                return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(stream);
        }
    }

    [DataContract] public sealed class Description {
        [DataMember(IsRequired=true)] public int api_version, library_version;
        [DataMember(IsRequired=true)] public string stream_id, selection_unit;
        [DataMember] public string core_version, core_build_id, build_id;
        [DataMember] public string desktop_host, desktop_version;
        [DataMember] public string[] operations;
    }
    [DataContract] public sealed class Reply {
        [DataMember(IsRequired=true)] public int api_version;
        [DataMember(IsRequired=true)] public string book_id, operation;
        [DataMember(IsRequired=true)] public Frame data;
    }
    [DataContract] public sealed class Frame {
        [DataMember(IsRequired=true)] public Cursor cursor;
        [DataMember(IsRequired=true)] public string kind;
        [DataMember] public string run_id;
        [DataMember] public Snapshot snapshot;
    }
    [DataContract] public sealed class Cursor {
        [DataMember(IsRequired=true)] public string stream_id, scope_id, revision;
        [DataMember(IsRequired=true)] public long sequence;
    }
    [DataContract] public sealed class Snapshot {
        [DataMember(IsRequired=true)] public string book, chapter_id, source_language;
        [DataMember(IsRequired=true)] public int chapter;
        [DataMember] public string run_id, run_stage, plan_blocked;
        [DataMember(IsRequired=true)] public Scope scope;
        [DataMember(IsRequired=true)] public Counts counts;
        [DataMember(IsRequired=true)] public Paragraph[] paragraphs;
        [DataMember(IsRequired=true)] public string[] missing;
        [DataMember(IsRequired=true)] public Unit[] units;
        [DataMember(IsRequired=true)] public Receipt[] receipts;
        [DataMember(IsRequired=true)] public Invalidation[] invalidations;

        public void Validate() {
            if (String.IsNullOrEmpty(book) || String.IsNullOrEmpty(chapter_id) || chapter < 0 ||
                paragraphs == null || units == null || receipts == null || invalidations == null ||
                scope == null || counts == null || missing == null || scope.paragraph_ids == null ||
                scope.editable_paragraph_ids == null || scope.translate_paragraph_ids == null)
                throw new InvalidDataException("Incomplete snapshot");
            var active = paragraphs.Where(p => p.in_scope).ToArray();
            var byId = units.ToDictionary(u => u.id);
            if (counts.units != units.Length || counts.paragraphs != paragraphs.Length ||
                counts.saved_paragraphs != paragraphs.Count(p => p.saved) ||
                counts.selected_units != units.Count(u => u.selected_hash != null) ||
                counts.finalized_units != units.Count(u => u.finalization == "finalized") ||
                counts.checked_units != units.Count(u => u.@checked) ||
                !missing.SequenceEqual(paragraphs.Where(p => !p.saved).Select(p => p.id)) ||
                paragraphs.Select(p => p.id).Distinct().Count() != paragraphs.Length ||
                paragraphs.Any(p => !byId.ContainsKey(p.unit) || p.selected != byId[p.unit].selected) ||
                scope.paragraphs != active.Length || scope.saved_paragraphs != active.Count(p => p.saved) ||
                scope.complete != (active.Length > 0 && active.All(p => p.saved && p.alignment != "candidate")) ||
                !scope.paragraph_ids.SequenceEqual(active.Select(p => p.id)) ||
                scope.editable_paragraph_ids.Except(scope.paragraph_ids).Any() ||
                scope.translate_paragraph_ids.Except(scope.paragraph_ids).Any())
                throw new InvalidDataException("Inconsistent selection, counts or scope");
        }
    }
    public sealed class Scope {
        public string[] paragraph_ids, editable_paragraph_ids, translate_paragraph_ids;
        public int paragraphs, saved_paragraphs;
        public bool complete;
    }
    public sealed class Counts {
        public int paragraphs, saved_paragraphs, units, selected_units, finalized_units, checked_units;
    }
    public sealed class Paragraph {
        public string id, unit, block, partial_request, selected, alignment, draft_action;
        public int order;
        public bool in_scope, saved;
    }
    public sealed class Unit {
        public string id, source_sha256, selected, selected_hash, candidate, candidate_basis, finalization, verification_basis;
        public long version, draft_version;
        public bool locked, manual, @checked;
        public Draft draft;
        public Checks checks;
        public Plan plan;
        public Actions actions;
    }
    public sealed class Plan {
        public string unit, next_action, reason;
        public string[] required, not_required, blocks;
        public bool @protected;
    }
    public sealed class Draft { public long base_version; public bool stale; public string text_hash, check_state; }
    public sealed class Checks { public Check audit, recheck; }
    public sealed class Check { public string state; public bool required; public Evidence evidence; }
    public sealed class Evidence {
        public string run_id, review, target_hash, target_kind, target_version, verdict;
        public bool matches_selected, carried;
    }
    public sealed class Actions { public Availability edit, confirm, preview_missing; }
    public sealed class Availability { public bool enabled; public string reason; }
    public sealed class Receipt {
        public string request, job, run_id, unit, stage, state, source_language, revision;
        public string[] blocks;
        public bool partial;
    }
    public sealed class Invalidation { public string unit_id; public string[] reasons; }

    public enum Result { Applied, Ignored, NeedSnapshot }

    // Consume on one client dispatcher. Capture Generation when sending a request.
    // Neither an unsolicited stream nor an old request may rebind the current view.
    public sealed class Reader {
        private string stream, book, scope, run;
        private long highWater;
        public long Generation { get; private set; }
        public Snapshot Page { get; private set; }
        public Cursor Position { get; private set; }

        public void Connect(Description host) {
            if (host == null || host.api_version != 1 || host.library_version != 9 ||
                host.selection_unit != "utf16" || String.IsNullOrEmpty(host.stream_id))
                throw new InvalidDataException("Incompatible desktop host");
            if (stream != host.stream_id) highWater = 0;
            stream = host.stream_id;
            book = scope = run = null;
            Clear();
        }
        public void Bind(string bookId, string scopeId, string runId) {
            if (stream == null || String.IsNullOrEmpty(bookId) || String.IsNullOrEmpty(scopeId))
                throw new InvalidDataException("Missing connection or query identity");
            book = bookId;
            scope = scopeId;
            run = runId;
            Clear();
        }
        private void Clear() {
            Generation++;
            Page = null;
            Position = null;
        }

        public Result Receive(long generation, Reply reply) {
            if (generation != Generation || scope == null) return Result.Ignored;
            if (reply == null || reply.api_version != 1 || reply.data == null || reply.data.cursor == null)
                throw new InvalidDataException("Incompatible reply");
            var frame = reply.data;
            var cursor = frame.cursor;
            if (reply.book_id != book || frame.run_id != run || cursor.stream_id != stream ||
                cursor.scope_id != scope || cursor.sequence <= highWater) return Result.Ignored;
            bool initial = reply.operation == "snapshot" && frame.kind == "snapshot";
            bool full = initial || (reply.operation == "events" && frame.kind == "resync");
            if (String.IsNullOrEmpty(cursor.revision) || (!full && (reply.operation != "events" ||
                (frame.kind != "changed" && frame.kind != "unchanged"))))
                throw new InvalidDataException("Invalid frame");
            if (frame.kind == "unchanged") {
                // Concurrent polls may return a heartbeat for an unseen revision.
                // Do not advance past its still-in-flight full snapshot.
                if (frame.snapshot != null || Position == null || Position.revision != cursor.revision)
                    return Result.NeedSnapshot;
            } else {
                var page = frame.snapshot;
                if (page == null || (!full && Page == null)) return Result.NeedSnapshot;
                if (page.book != book || page.run_id != run) return Result.Ignored;
                page.Validate();
                if (Page != null && (page.chapter_id != Page.chapter_id ||
                    !page.scope.paragraph_ids.SequenceEqual(Page.scope.paragraph_ids))) return Result.NeedSnapshot;
                Page = page;
            }
            Position = cursor;
            highWater = cursor.sequence;
            return Result.Applied;
        }
    }
}
