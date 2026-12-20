using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows.Documents;

sealed class Passage {
    public string Ja, Zh;
    public Run Run;
    public int Version = 1;
    public string Display { get { return Zh ?? "〔缺譯〕　" + Ja; } }
    public Passage(string ja, string zh) { Ja = ja; Zh = zh; }
}

static class Story {
    public static List<Passage> Chapter() {
        var p = new List<Passage> {
            new Passage("月が川面に落ちた晩だけ、渡し守は二度、鈴を鳴らす。一度は生きている者のため、もう一度は帰り道を忘れた者のために。","只有月亮落進河裡的夜晚，渡船人才會搖兩次鈴。頭一聲，是給活人聽的。第二聲，才是給那些忘了回家路的人。"),
            new Passage("千歳が桟橋に着いたとき、二つ目の音がまだ霧の中で震えていた。","千歲趕到棧橋時，第二聲鈴響還在霧裡輕輕顫著。"),
            new Passage("「遅かったね。もう、お客さんが一人来てるよ」","「來晚了呢。已經有位客人在等妳了。」"),
            new Passage("祖母の声だった。けれど、舟をつないだ杭の向こうには、赤い鼻緒の下駄が一足、きちんと揃えてあるだけだ。",null),
            new Passage("「おばあちゃん。向こう岸へ行くのは、今夜は私の番でしょう？」","「奶奶，今晚不是輪到我去對岸了嗎？」"),
            new Passage("返事の代わりに、小さな手が舟べりから伸びて、千歳の袖を引いた。",null),
            new Passage("「切符なら持ってるよ。ほら、ここに名前だって書いてある」","「我有船票喔。妳看，上頭還寫了名字。」"),
            new Passage("濡れた半券には、𠮷野とだけあった。その下に、鉛筆で小さく Cafe\u0301 と書き足してある。","濕透的票根上，只印了「𠮷野」兩個字。底下有人用鉛筆補了一行小小的 Cafe\u0301。"),
            new Passage("それは十年前、川底に沈んだ喫茶店の名前だった。","那是十年前沉入河底的咖啡館。"),
            new Passage("千歳は櫂を取った。舟の底で、忘れ物の鈴が一つ、ころりと転がった。","千歲拿起槳。有人忘在船底的小鈴鐺，骨碌一聲滾到了她腳邊。"),
            new Passage("「あの店の窓にはね、川を渡った人の名前が一つずつ、白い字で書いてあるんだ」","「那家店的窗上，用白漆一個個寫著渡過河的人的名字。」"),
            new Passage("「じゃあ、窓を拭いたら、みんな帰れるの？」","「那麼，只要把窗戶擦乾淨，大家就都能回家了嗎？」")
        };
        for (int i=1; i<=100; i++) {
            p.Add(new Passage(i+"枚目の札をめくると、水に沈んだ町が一つ、灯りをともした。", "千歲翻開第 "+i+" 張木牌，沉在水底的小鎮便多亮了一盞燈。"));
            p.Add(new Passage("水の底から、誰かが戸をたたく音が聞こえる。女の子は両手で膝を抱え、耳を澄ませた。","水底傳來一陣敲門聲。小女孩雙手抱膝，側過臉靜靜地聽。"));
            p.Add(new Passage("まだ違う。そう言うたびに、舟は窓一つ分だけ、深く沈んでいった。","「還不是這裡。」她每說一次，小舟就往下沉一扇窗那麼深。"));
        }
        p.Add(new Passage("最後の窓は、舟のすぐ下で淡く光っていた。","最後一扇窗就在船底下，透著微光。"));
        p.Add(new Passage("白い字を一つだけ、千歳は袖で拭った。","千歲伸出衣袖，只擦去了一個名字。"));
        p.Add(new Passage("その朝、祖母は十年ぶりに、二人分の珈琲を淹れた。","那天早晨，奶奶隔了十年，頭一回煮了兩人份的咖啡。"));
        return p;
    }
    public static int[] Stops(string s) {
        var a = new List<int>(StringInfo.ParseCombiningCharacters(s));
        a.Add(s.Length);
        return a.ToArray();
    }
    public static int Limit(string text, int offset, bool ceil) {
        int[] a=Stops(text);
        int i=Array.BinarySearch(a,offset);
        return i>=0 ? offset : a[ceil ? ~i : ~i-1];
    }
    static bool Latin(char c) {
        return (c>='A' && c<='Z') || (c>='a' && c<='z') || (c>='0' && c<='9');
    }
    // Choose a column boundary between text elements, without altering the source.
    // Overlong words and punctuation-only input fall back to a full column.
    public static int ColumnEnd(string text,int[] stops,int start,int rows,int count) {
        int limit=Math.Min(count,start+rows);
        if(limit==count) return count;
        for(int k=limit;k>start;k--) {
            char left=text[stops[k-1]], right=text[stops[k]];
            if("。、，．！？：；…」』）〕】》〉、".IndexOf(right)>=0) continue;
            if("「『（〔【《〈".IndexOf(left)>=0) continue;
            if(Latin(left) && Latin(right)) continue;
            return k;
        }
        return limit;
    }
    public static bool Valid(string s) {
        if (string.IsNullOrWhiteSpace(s)) return false;
        for(int i=0; i<s.Length; i++) {
            if (char.IsControl(s[i]) || s[i]=='\u2028' || s[i]=='\u2029') return false;
            if (char.IsSurrogate(s[i]) && !char.IsSurrogatePair(s,i++)) return false;
        }
        return true;
    }
    public static bool Check() {
        var p=Chapter();
        string sample="甲乙丙丁。」「Cafe\u0301」";
        int[] stops=Stops(sample);
        return p.Count==315 && p[3].Zh==null && p[4].Zh!=null && p[5].Zh==null
            && Limit("𠮷e\u0301",1,false)==0 && Limit("𠮷e\u0301",3,true)==4
            && ColumnEnd(sample,stops,0,5,stops.Length-1)==3
            && ColumnEnd(sample,stops,0,10,stops.Length-1)==6
            && ColumnEnd("abcdefgh",Stops("abcdefgh"),0,6,8)==6
            && !Valid("\ud800") && !Valid("x\ny") && Valid("𠮷e\u0301");
    }
}
