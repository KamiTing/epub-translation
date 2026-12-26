namespace Workshop.Desktop;

// The editor and the review dialog describe the same selected manuscript.
// A positive model vote does not by itself finalize the unit.
internal static class ReviewLabels
{
    internal static string Stages(string audit, string recheck, bool verified, bool pendingApproval)
    {
        string Label(string state) => state switch
        {
            "approved" when verified || pendingApproval => "通過",
            "approved" => "曾通過，依據待核對",
            "uncertain" => "待判",
            "rejected" => "未通過",
            "different_target" => "舊版判定不適用",
            "missing_evidence" => "缺少依據",
            "carried_unverified" => "沿用紀錄待核對",
            "no_selection" => "尚無選稿",
            "not_required" => "未啟用",
            _ => "未查"
        };
        return $"審核{Label(audit)} · 複查{Label(recheck)}" +
            (pendingApproval ? " · 待人工確認" : "");
    }
}
