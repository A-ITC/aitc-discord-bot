"""投稿種別と実行年からAITCのお知らせ本文を組み立てる。"""

from domain.value_objects.announcement_type import AnnouncementType

_MONTHLY_TEXT = {
    AnnouncementType.JAN: "🎍{year}年になりました！\nあけましておめでとうございます！🎉🎉\n今年もAITCをよろしくお願いします！",
    AnnouncementType.FEB: "2月になりました。まだまだ寒いですね！\n夏のコミケはこのくらいの時期にサークル参加受付です。参加される方はご注意",
    AnnouncementType.MAR: "3月！\n卒業シーズン！\nITCは新入生が入って来る時期ですね",
    AnnouncementType.APR: "4月です！\n暖かくなって来始めたでしょうか。AITCにいる現役生は新歓頑張ってください！",
    AnnouncementType.MAY: "もう5月ですね。環境変化が落ち着きはじめましたでしょうか。",
    AnnouncementType.JUN: "6月。梅雨の時期です。家での作業が捗りますね",
    AnnouncementType.JUL: "7月！\n夏！",
    AnnouncementType.AUG: "8月1日です！\n夏コミの参加や冬コミのサークル申込される方は頑張ってください〜",
    AnnouncementType.SEP: "9月。9月。9月……",
    AnnouncementType.OCT: "10月！？！？！？",
    AnnouncementType.NOV: "11月です。理大祭の時期です！\n同窓会参加される方はよろしくお願いします！",
    AnnouncementType.DEC: "いよいよ12月になりました！！\n今年もありがとうございました！！\n冬コミ参加される方は頑張って下さい！",
}


def announcement_text(post_type: AnnouncementType, year: int) -> str:
    """指定の月または周年のお知らせ本文を返す。"""
    if post_type is AnnouncementType.ANNUAL:
        return f"## AITCサーバー{year - 2021}周年！\nめでたい！\n今後ともよろしくお願いします！"
    return _MONTHLY_TEXT[post_type].format(year=year)
