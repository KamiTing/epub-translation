using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;

sealed class Reader {
    [STAThread] static int Main(string[] args) {
        if (args.Contains("--check")) return Story.Check() ? 0 : 1;
        var app = new Application();
        return app.Run(new Reader().window);
    }
    readonly List<Passage> pages = Story.Chapter();
    readonly Window window;
    readonly RichTextBox book;
    readonly TextBox draft;
    readonly ScrollViewer preview, compare;
    readonly StackPanel columns;
    readonly Brush paper, gold, mint;
    readonly Stack<Change> history = new Stack<Change>();
    bool busy, writing, vertical, composing, restoreHidden;
    double horizontalOffset;
    bool shortened;
    CultureInfo traditional;
    readonly InputLanguageManager languages = InputLanguageManager.Current;
    int first, last, start, finish;
    Change pending;
    class Change {
        public int Index, Start, Finish;
        public double Offset, Y;
        public string Old;
    }
    T Get<T>(string name) { return (T)window.FindName(name); }
    Button Btn(string name) { return Get<Button>(name); }
    TextBlock Label(string name) { return Get<TextBlock>(name); }
    void Show(string name, bool visible) { Get<UIElement>(name).Visibility=visible ? Visibility.Visible : Visibility.Collapsed; }
    bool On(string name) { return Get<UIElement>(name).Visibility==Visibility.Visible; }
    void Hint(string s) { Label("tip").Text=s; }
    void Status(string s) { Label("status").Text=s; }

    Reader() {
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Reader.xaml"))
            window=(Window)XamlReader.Load(stream);
        window.MaxHeight=SystemParameters.WorkArea.Height;
        window.MaxWidth=SystemParameters.WorkArea.Width;
        book=Get<RichTextBox>("book"); draft=Get<TextBox>("draft");
        compare=Get<ScrollViewer>("compare"); preview=Get<ScrollViewer>("preview"); columns=Get<StackPanel>("columns");
        paper=book.Foreground; gold=(Brush)window.FindResource("gold"); mint=(Brush)window.FindResource("mint");
        var doc=new FlowDocument {
            PagePadding=new Thickness(0), FontSize=20,
            FontFamily=new FontFamily("PMingLiU, MingLiU-ExtB, Microsoft JhengHei"), LineHeight=36,
            Foreground=paper, TextAlignment=TextAlignment.Left
        };
        foreach(var p in pages) {
            p.Run=new Run(p.Display) { Foreground=p.Zh==null ? gold : paper };
            doc.Blocks.Add(new Paragraph(p.Run) { Margin=new Thickness(0,0,0,14) });
        }
        book.Document=doc;
        book.IsUndoEnabled=false;
        book.SelectionChanged += delegate { if(!busy && !writing && !vertical) UpdateSelection(); };
        book.AddHandler(ScrollViewer.ScrollChangedEvent,new ScrollChangedEventHandler(delegate { Progress(); }));
        Btn("top").Click += delegate { Jump(0); };
        Btn("end").Click += delegate { Jump(pages.Count-1); };
        Btn("missing").Click += delegate { Missing(); };
        Btn("source").Click += delegate { Source(); };
        Btn("edit").Click += delegate { Edit(); };
        Btn("cancel").Click += delegate { Cancel(); };
        Btn("save").Click += delegate { Save(); };
        Btn("undo").Click += delegate { Undo(); };
        Btn("direction").Click += delegate { Direction(!vertical); };
        Btn("rail").Click += delegate { Sidebar(!On("panel")); book.Focus(); };
        preview.SizeChanged += delegate { if(vertical) Columns(); };
        window.PreviewKeyDown += KeyPress;
        window.Loaded += delegate { Jump(0); };
        draft.AddHandler(TextCompositionManager.PreviewTextInputStartEvent,
            new TextCompositionEventHandler(delegate { Composition(true); }),true);
        draft.AddHandler(TextCompositionManager.PreviewTextInputUpdateEvent,
            new TextCompositionEventHandler(delegate { Composition(true); }),true);
        draft.AddHandler(TextCompositionManager.PreviewTextInputEvent,
            new TextCompositionEventHandler(delegate { Composition(false); }),true);
        InputLanguageManager.SetRestoreInputLanguage(draft,true);
        languages.InputLanguageChanged += delegate { LanguageStatus(); };
        draft.GotKeyboardFocus += delegate { LanguageStatus(); };
        draft.LostKeyboardFocus += delegate {
            // One deliberate activation only. WPF handles restoration on focus loss.
            draft.ClearValue(InputLanguageManager.InputLanguageProperty);
            Composition(false);
        };
        Btn("chooseTw").Click += delegate {
            if(writing && !composing && traditional!=null) {
                InputLanguageManager.SetInputLanguage(draft,traditional);
                draft.Focus();
                LanguageStatus();
            }
        };
        window.Closing += delegate { if(draft.IsKeyboardFocusWithin) Label("original").Focus(); };
        DataObject.AddPastingHandler(draft,delegate(object sender,DataObjectPastingEventArgs e) {
            string s=e.DataObject.GetData(DataFormats.UnicodeText) as string;
            if(s==null || !Story.Valid(s)) { e.CancelCommand(); Hint("請貼上單段文字，不可包含換行或控制字元。"); }
        });
        Refresh();
    }
    void Composition(bool active) {
        composing=active;
        Btn("save").IsEnabled=Btn("cancel").IsEnabled=Btn("chooseTw").IsEnabled=!active;
        LanguageStatus();
    }
    void LanguageStatus() {
        if(!writing) return;
        CultureInfo current=languages.CurrentInputLanguage;
        string lang=current==null || String.IsNullOrEmpty(current.Name) ? "語言未回報" : current.Name;
        Label("language").Text=lang+"　·　"+(composing ? "組字中" : "未組字");
    }
    void KeyPress(object o, KeyEventArgs e) {
        bool ctrl=Keyboard.Modifiers==ModifierKeys.Control;
        bool none=Keyboard.Modifiers==ModifierKeys.None;
        if(e.Key==Key.ImeProcessed || e.Key==Key.DeadCharProcessed || composing) return;
        if(e.IsRepeat && (e.Key==Key.Escape || e.Key==Key.Enter)) return;
        if(none && e.Key==Key.Escape) Cancel();
        else if(writing) {
            if(ctrl && e.Key==Key.Enter) Save();
            else return;
        }
        else if(ctrl && e.Key==Key.K) Source();
        else if(none && e.Key==Key.F2) Edit();
        else if(none && e.Key==Key.F8) Missing();
        else if(ctrl && e.Key==Key.Z) Undo();
        else if(ctrl && e.Key==Key.Home) Jump(0);
        else if(ctrl && e.Key==Key.End) Jump(pages.Count-1);
        else return;
        e.Handled=true;
    }
    void Progress() {
        double f=book.ExtentHeight<=book.ViewportHeight ? 0 : book.VerticalOffset/(book.ExtentHeight-book.ViewportHeight);
        Label("progress").Text= writing ? "" : vertical ? (shortened ? "直排每段最多顯示 512 字，請回橫排閱讀全文" : "直排試讀　·　由右至左") : "全章 "+pages.Count+" 段　　"+f.ToString("0%");
    }
    void Refresh() {
        int count=pages.Count(p=>p.Zh==null);
        Btn("missing").Content=count==0 ? "已補齊" : "首個缺段  ·  "+count;
        Btn("missing").IsEnabled=count>0 && !writing;
        Btn("undo").IsEnabled=history.Count>0 && !writing;
        Progress();
    }
    void Sidebar(bool visible) {
        var col=Get<ColumnDefinition>("railSize");
        col.MinWidth=visible ? 345 : 0;
        col.Width=visible ? new GridLength(0.49,GridUnitType.Star) : new GridLength(0);
        Show("panel",visible);
        Btn("rail").Content=visible ? "收起對照" : "展開對照";
    }
    int Locate(TextPointer pt) {
        int lo=0, hi=pages.Count-1;
        while(lo<hi) {
            int mid=(lo+hi)/2;
            if (pt.CompareTo(((Paragraph)pages[mid].Run.Parent).ContentEnd)>0) lo=mid+1;
            else hi=mid;
        }
        return lo;
    }
    int Position(TextPointer pt,int index,bool ceil) {
        var p=pages[index];
        int n=Math.Max(0,Math.Min(p.Display.Length,p.Run.ContentStart.GetOffsetToPosition(pt)));
        return Story.Limit(p.Display,n,ceil);
    }
    static string Place(int i) { return "區塊 "+(i/3+1).ToString("00")+"　·　第 "+(i%3+1)+" / 3 段"; }
    void UpdateSelection() {
        var sel=book.Selection;
        first=Locate(sel.Start); last=Locate(sel.End);
        start=Position(sel.Start,first,false); finish=Position(sel.End,last,true);
        var p=pages[first];
        var cross=first!=last;
        bool gap=p.Zh==null;
        string scope=cross ? "跨段選取　·　唯讀" : gap ? "此段缺譯" : start==finish ? "本段譯文" : "選取譯文　·　只改此處";
        Label("location").Text=Place(first);
        int done=pages.Skip(first/3*3).Take(3).Count(x=>x.Zh!=null);
        Label("version").Text=cross ? "至 "+Place(last) : "區塊已譯 "+done+" / 3　　"+(gap ? "尚無譯稿" : "工作稿 v"+p.Version);
        Label("original").Text=cross ? p.Ja+"\n⋯\n"+pages[last].Ja : p.Ja;
        Label("before").Text=first>0 ? pages[first-1].Ja : "章首";
        Label("after").Text=last+1<pages.Count ? pages[last+1].Ja : "章末";
        Label("scope").Text=scope;
        Label("excerpt").Text=cross ? "從第 "+(first+1)+" 段到第 "+(last+1)+" 段，僅顯示首尾原文。" :
            gap ? "正文暫列日文，可為本段補稿。" : start==finish ? p.Zh : p.Zh.Substring(start,finish-start);
        Btn("edit").Content=gap ? "補稿  F2" : "手改  F2";
        Btn("edit").IsEnabled=!cross && (gap || start<finish) && !vertical;
        Show("nearby",false);
        Btn("source").Content="查原文  Ctrl+K";
        compare.ScrollToTop();
        Hint(vertical ? "直排僅供試讀，切回橫排即可框選。" : cross ? "跨段無法手改，請在同一段內重新框選。" :
             gap ? "補稿只寫入此段，保留同區塊的其他譯文。" :
             start==finish ? "請在正文拖曳選字，再按 F2 手改。" : "儲存只改選取文字，不會定案整段。");
        Status(vertical ? "預覽目前區塊　·　按 Esc 回橫排" : cross ? "跨段唯讀　·　請重新選取單段內的文字" :
               start==finish ? "拖曳選字　　Ctrl+K 查原文　　F2 手改　　F8 找缺段" : "已選取　"+Place(first)+"　　Ctrl+K 查原文　　F2 手改");
    }
    void Source() {
        bool open=On("panel") && On("nearby");
        if(open) { Cancel(); return; }
        if(!On("panel")) { restoreHidden=true; Sidebar(true); }
        Show("nearby",true); Btn("source").Content="返回  Esc";
        Label("original").Focus(); compare.ScrollToTop();
        Status("已展開前後段日文　·　按 Esc 返回正文");
    }
    void Missing() {
        int i=pages.FindIndex(p=>p.Zh==null);
        if(i>=0) { Sidebar(true); Jump(i); Status("已定位首個缺段　·　按 F2 補稿"); }
    }
    TextPointer Pointer(int i,int offset) { return pages[i].Run.ContentStart.GetPositionAtOffset(offset,LogicalDirection.Forward); }
    void Jump(int i) {
        if(vertical) Direction(false);
        ReturnTo(new Change { Index=i, Start=0, Finish=0, Offset=i==0 ? 0 : -1, Y=38 },0);
    }
    double Y(TextPointer pt) {
        Rect rect=pt.GetCharacterRect(LogicalDirection.Forward);
        return rect.IsEmpty ? 0 : rect.Top;
    }
    void ReturnTo(Change c,int end) {
        busy=true;
        var a=Pointer(c.Index,c.Start);
        book.Focus();
        book.Selection.Select(a,Pointer(c.Index,end));
        book.UpdateLayout();
        if(c.Offset>=0) book.ScrollToVerticalOffset(c.Offset);
        book.UpdateLayout();
        if(c.Offset<0 || (c.Offset>0 && Math.Abs(Y(a)-c.Y)>1)) {
            book.ScrollToVerticalOffset(Math.Max(0,book.VerticalOffset+Y(a)-c.Y));
        }
        busy=false;
        UpdateSelection(); Refresh();
    }
    void Mode(bool active) {
        writing=active;
        book.IsHitTestVisible=!writing;
        book.Focusable=!writing;
        Show("actions",!active); Show("editing",active); Show("entry",active);
        Show("language",active);
        foreach(string n in new[]{"direction","top","end","rail"}) Btn(n).IsEnabled=!active;
        Refresh();
    }
    void Edit() {
        if(vertical) Direction(false);
        if(!On("panel")) { restoreHidden=true; Sidebar(true); }
        if(!Btn("edit").IsEnabled) { book.Focus(); return; }
        var p=pages[first];
        pending=new Change {Index=first,Start=p.Zh==null?0:start,Finish=p.Zh==null?0:finish,
                           Offset=book.VerticalOffset,Y=Y(book.Selection.Start),Old=p.Zh};
        Mode(true);
        Composition(false);
        draft.IsUndoEnabled=false;
        draft.Text=p.Zh==null ? "" : p.Zh.Substring(start,finish-start);
        draft.IsUndoEnabled=true;
        draft.Focus(); draft.SelectAll();
        var available=languages.AvailableInputLanguages;
        traditional=available==null ? null : available.OfType<CultureInfo>().FirstOrDefault(x=>x.Name=="zh-TW");
        Show("chooseTw",traditional!=null);
        compare.UpdateLayout();
        Get<StackPanel>("entry").BringIntoView();
        Hint("只存於本視窗。輸入法選字完成後再儲存。");
        Status("編輯中　·　Ctrl+Enter 儲存　　Esc 取消　　Ctrl+Z 復原輸入");
    }
    void CloseEditor() {
        Composition(false);
        Mode(false);
        if(restoreHidden) Sidebar(false);
        restoreHidden=false;
    }
    void Cancel() {
        if(composing) return;
        if(writing) {
            CloseEditor(); ReturnTo(pending,pending.Finish);
            Status("已取消，原稿未變動。"); return;
        }
        if(restoreHidden) Sidebar(false);
        restoreHidden=false;
        if(vertical) { Direction(false); return; }
        book.Focus(); UpdateSelection();
    }
    void SetText(int i,string text) {
        busy=true;
        var p=pages[i];
        p.Zh=text; p.Version++;
        p.Run.Text=p.Display; p.Run.Foreground=text==null ? gold : paper;
        busy=false;
    }
    void Save() {
        if(composing) { Hint("請先完成輸入法選字，再儲存。"); draft.Focus(); return; }
        var c=pending;
        string s=draft.Text;
        if(!Story.Valid(s)) { Hint("請輸入非空白的單段文字，不可換行。"); draft.Focus(); return; }
        string text=c.Old==null ? s : c.Old.Substring(0,c.Start)+s+c.Old.Substring(c.Finish);
        if(text==c.Old) { Cancel(); Status("內容相同，未新增修訂。"); return; }
        if(Story.Limit(text,c.Start,false)!=c.Start || Story.Limit(text,c.Start+s.Length,true)!=c.Start+s.Length) {
            Hint("新文字會與選取範圍外的字元合併，請改選完整字元。"); return;
        }
        history.Push(c);
        SetText(c.Index,text);
        CloseEditor(); ReturnTo(c,c.Start+s.Length);
        Status("已儲存於本視窗　·　"+Place(c.Index)+"　　Ctrl+Z 復原");
    }
    void Undo() {
        if(history.Count==0) return;
        if(vertical) Direction(false);
        var c=history.Pop();
        SetText(c.Index,c.Old); ReturnTo(c,c.Finish);
        Status("已復原上次儲存　·　"+Place(c.Index));
    }
    void Direction(bool active) {
        if(active) horizontalOffset=book.VerticalOffset;
        vertical=active;
        // Keep the horizontal document laid out and its selection alive.
        book.Visibility=active ? Visibility.Hidden : Visibility.Visible;
        Show("preview",active);
        Btn("direction").Content=active ? "回到橫排" : "直排試讀";
        if(active) { Columns(); preview.Focus(); }
        else {
            book.Focus();
            book.UpdateLayout();
            book.ScrollToVerticalOffset(horizontalOffset);
            book.UpdateLayout();
        }
        UpdateSelection(); Progress();
    }
    TextBlock Glyph(string text,double size,Brush color) {
        return new TextBlock { Text=text, FontSize=size, Foreground=color,
            FontFamily=new FontFamily("PMingLiU, MingLiU-ExtB, Yu Gothic"),
            TextAlignment=TextAlignment.Center, Height=size+4, Width=size+4 };
    }
    void Columns() {
        columns.Children.Clear();
        shortened=false;
        var title=new StackPanel { Margin=new Thickness(18,4,0,0) };
        foreach(char c in "月渡の舟") title.Children.Add(Glyph(c.ToString(),24,gold));
        columns.Children.Add(title);
        var ruby=new StackPanel();
        foreach(char c in "つきわたり") ruby.Children.Add(Glyph(c.ToString(),10,mint));
        columns.Children.Add(ruby);
        int rows=Math.Max(6,(int)(preview.ActualHeight-68)/26);
        for(int i=first/3*3; i<first/3*3+3; i++) {
            Passage p=pages[i];
            string s=p.Display;
            int[] stops=Story.Stops(s);
            int count=Math.Min(stops.Length-1,512);
            if(count<stops.Length-1) shortened=true;
            StackPanel col=null;
            int next=0;
            for(int j=0;j<count;j++) {
                if(j==next) {
                    next=Story.ColumnEnd(s,stops,j,rows,count);
                    col=new StackPanel { Margin=new Thickness(6,4,j==0 ? 16 : 6,0) };
                    columns.Children.Insert(0,col);
                }
                string ch=s.Substring(stops[j],stops[j+1]-stops[j]);
                int ix="「」『』（）〔〕".IndexOf(ch,StringComparison.Ordinal);
                if(ix>=0) ch="﹁﹂﹃﹄︵︶︹︺"[ix].ToString();
                col.Children.Add(Glyph(ch,22,p.Zh==null ? gold : i==first ? mint : paper));
            }
        }
        Progress();
        preview.ScrollToRightEnd();
    }
}
