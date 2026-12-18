"""Torznab XML."""
from email.utils import formatdate
from xml.sax.saxutils import escape, quoteattr

from . import __version__


def caps():
    return ('<?xml version="1.0" encoding="UTF-8"?><caps>'
            '<server version="%s" title="EasyJack"/>'
            '<limits max="100" default="50"/>'
            '<searching>'
            '<search available="yes" supportedParams="q"/>'
            '<tv-search available="yes" supportedParams="q,season,ep,imdbid,tmdbid"/>'
            '<movie-search available="yes" supportedParams="q,imdbid,tmdbid"/>'
            '</searching><categories>'
            '<category id="2000" name="Movies"/><category id="2030" name="Movies/SD"/>'
            '<category id="2040" name="Movies/HD"/><category id="2045" name="Movies/UHD"/>'
            '<category id="5000" name="TV"/><category id="5030" name="TV/SD"/>'
            '<category id="5040" name="TV/HD"/><category id="5045" name="TV/UHD"/>'
            '<category id="5070" name="TV/Anime"/>'
            '</categories></caps>' % __version__)


def feed(releases):
    now = formatdate(usegmt=True)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" '
           'xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>',
           '<title>EasyJack</title><description>EasyJack via Easy Streams</description>'
           '<link>http://localhost/</link>']
    a = lambda n, v: '<torznab:attr name="%s" value=%s/>' % (n, quoteattr(str(v)))
    for r in releases:
        out.append("<item>")
        out.append("<title>%s</title>" % escape(r["title"]))
        out.append("<guid>%s</guid>" % r["hash"])
        out.append("<link>%s</link>" % escape(r["magnet"]))
        out.append("<pubDate>%s</pubDate>" % (formatdate(r["ts"], usegmt=True) if r.get("ts") else now))
        out.append("<size>%d</size>" % r["size"])
        out.append('<enclosure url=%s length="%d" type="application/x-bittorrent"/>'
                   % (quoteattr(r["magnet"]), r["size"]))
        for c in r["cats"]:
            out.append("<category>%d</category>" % c)
            out.append(a("category", c))
        out += [a("size", r["size"]), a("seeders", r.get("seeders", 1)), a("peers", r.get("peers", 1)),
                a("infohash", r["hash"]), a("magneturl", r["magnet"]),
                a("downloadvolumefactor", 1), a("uploadvolumefactor", 1)]
        if r.get("imdb") and str(r["imdb"]).startswith("tt"):
            out += [a("imdb", str(r["imdb"])[2:]), a("imdbid", r["imdb"])]
        if r.get("tmdb"):
            out.append(a("tmdbid", r["tmdb"]))
        out.append("</item>")
    out.append("</channel></rss>")
    return "".join(out)


def error(code, desc):
    return '<?xml version="1.0" encoding="UTF-8"?><error code="%d" description=%s/>' % (code, quoteattr(desc))
