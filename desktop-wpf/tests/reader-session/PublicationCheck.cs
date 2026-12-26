using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Controls;
using System.Xml.Linq;

namespace Workshop.Desktop;

internal partial class SessionWindow
{
    internal static async Task<int> CheckPublication(string folder)
    {
        if (Directory.Exists(folder) || File.Exists(folder)) return 2;
        Directory.CreateDirectory(folder);
        try
        {
            var root = Path.Combine(folder, "publication");
            var w = await Hidden(root);
            string original = w.Paper.EditorText;
            int seam = original.IndexOf("霧的另一頭", StringComparison.Ordinal);
            Require(seam > 0 && original[seam-1] != '\n', "existing join");
            async Task OpenPreview()
            {
                await w.Click(w.More);
                await w.Click(w.Item("匯出本章"));
                Require(w.Items.Children.OfType<TextBlock>().Any(t => t.Text.Contains("單語試閱")),
                    "single preview " + w.Status.Text);
            }
            await OpenPreview();
            await w.Click(w.Item("改為雙語"));
            Require(!Directory.Exists(Path.Combine(root,"editions")) &&
                w.Items.Children.OfType<TextBlock>().Any(t => t.Text.Contains("原文 45 段，現稿 44 段")),
                "bilingual scope " + w.Status.Text);
            w.Capture(Path.Combine(folder,"publication.png"));
            await w.Click(w.Item("另存雙語"));
            var first = w.exported ?? throw new InvalidDataException(w.Status.Text);
            Require(ReadPreview(first) == original, "bilingual translation alignment");
            using (var zip = ZipFile.OpenRead(first))
            using (var data = zip.GetEntry("EPUB/chapter.xhtml")!.Open())
            {
                var paragraphs = XDocument.Load(data).Descendants().Where(e => e.Name.LocalName == "p");
                var sources = paragraphs.Where(p => (string?)p.Attribute("class") == "source").ToArray();
                Require(sources.Length == 45 && sources[2].Parent == sources[3].Parent &&
                    sources[2].Parent!.Elements().Count(e => (string?)e.Attribute("class") == "translation") == 1,
                    "two source paragraphs and a single translation");
            }
            w.Paper.SelectOffsets(seam,seam);
            w.Paper.InsertText("\n");
            await w.Ready();
            await OpenPreview();
            await w.Click(w.Item("另存單語"));
            Require(w.exported != first && ReadPreview(w.exported!) == original.Insert(seam,"\n") &&
                ReadPreview(first) == original && w.Version == 1, "old file modified or new layout lost " + w.Status.Text);
            await w.CloseChecked();
            File.WriteAllText(Path.Combine(folder,"passed.txt"),
                "Bilingual joined excerpts, no writing from preview, split at seam, monolingual output, first EPUB unchanged.");
            return 0;
        }
        catch (Exception ex)
        {
            File.WriteAllText(Path.Combine(folder,"failure.txt"), ex.ToString());
            return 1;
        }
    }
}
