"""A fake Bellhaven website + CRM API for offline tests. Same page markup and account fields as the
real sandbox, with one made-up example of every case the matcher handles."""
from flask import Flask, jsonify, request, abort

TOKEN = "test-token"
SNF, AL = "Short-Term Rehabilitation & Nursing", "Assisted Living"

SITE = [  # slug, name, street, city, state, zip, care offerings, phone, administrator, in directory?
    ("bellhaven-of-wooster", "Bellhaven of Wooster", "100 Main St", "Wooster", "OH", "44691", [SNF], "(330) 555-0101", "Ann Lee", True),
    ("bellhaven-of-marion", "Bellhaven of Marion", "200 Oak Ave", "Marion", "OH", "43302", [SNF], "(330) 555-0102", "Bo Diaz", True),
    ("bellhaven-of-tiffin", "Bellhaven of Tiffin", "300 Elm Rd", "Tiffin", "OH", "44883", [SNF], "(330) 555-0103", "Cy Park", True),
    ("bellhaven-terrace-of-akron", "Bellhaven Terrace of Akron", "400 N Pine St", "Akron", "OH", "44301", [AL], "(330) 555-0104", "Di Voss", True),
    ("amberly-manor", "Amberly Manor", "500 Lake Dr", "Hudson", "OH", "44236", [AL], "(330) 555-0105", "Ed Ruiz", True),
    ("bellhaven-at-union-square", "Bellhaven at Union Square", "600 Union Square Dr", "New Albany", "OH", "43054", [AL], "(330) 555-0106", "Flo Kim", True),
    ("bellhaven-meadows-of-findlay", "Bellhaven Meadows of Findlay", "1800 N Blanchard St", "Findlay", "OH", "45840", [AL, "Memory Support"], "(330) 555-0107", "Gus Hale", False),
    ("bellhaven-of-kettering", "Bellhaven of Kettering", "700 Far Hills Pike", "Kettering", "OH", "45429", [SNF], "(330) 555-0108", "Hal Odom", True),
    ("bellhaven-of-carlisle", "Bellhaven of Carlisle", "800 Hanover St", "Carlisle", "PA", "17013", [SNF], "(330) 555-0109", "Ida Moss", True),
    ("bellhaven-of-new-carlisle", "Bellhaven of New Carlisle", "900 Jefferson St", "New Carlisle", "OH", "45344", [SNF], "(330) 555-0110", "Jo Nash", True),
    ("bellhaven-of-ashtabula", "Bellhaven of Ashtabula", "10 Prospect Rd", "Ashtabula", "OH", "44004", [SNF], "(330) 555-0111", "Kai Roe", True),
    ("bellhaven-of-portsmouth", "Bellhaven of Portsmouth", "20 Gallia St", "Portsmouth", "OH", "45662", [SNF], "(330) 555-0112", "Lu Tran", True),
]

PARENTS = {"P1": "Bellhaven Senior Living (Parent Account)", "P3": "Harborview Care Group (Parent Account)",
           "P4": "Cedar Trail Communities (Parent Account)", "P5": "Millstone Health Partners (Parent Account)"}


def acct(id, name, street="", city="", state="", zip="", parent_id="", care="Skilled Nursing", rev=0, ar=0, phone="(000) 000-0000"):
    return {"account_id": id, "name": name, "parent_id": parent_id, "parent_name": PARENTS.get(parent_id, ""),
            "billing_street": street, "billing_city": city, "billing_state": state, "billing_zip": zip,
            "care_type": care, "status": "Active", "phone": phone, "lifetime_revenue": rev, "outstanding_ar": ar,
            "chow_current_account": "", "duplicate_of_account": "", "note": ""}


def seed():
    return [acct(i, n, care="") for i, n in PARENTS.items()] + [
        acct("A1", "Bellhaven of Wooster", "100 Main Street", "Wooster", "OH", "44691", "P1", rev=5000, ar=100),    # clean match
        acct("A2", "Harborview of Marion", "200 Oak Avenue", "Marion", "OH", "43302", "P3"),                        # rename + re-parent
        acct("A3", "Bellhaven of Tiffin", "300 Elm Road", "Tiffin", "OH", "44883", "P4", rev=9000, ar=1200),        # CHOW (billing hold)
        acct("A4", "Riverbend Manor Care Center", "400 N. Pine St", "Akron", "OH", "44301", "P1", "Assisted Living", rev=10),  # old name
        acct("A5", "Bellhaven Terrace of Akron", "400 North Pine Street", "Akron", "OH", "44301", "P3", "Assisted Living"),    # duplicate of A4
        acct("A6", "Amberly Manor", "918 S Nevada Ave", "Colorado Springs", "CO", "80903", "", "Assisted Living"),  # same name, other state
        acct("A7", "Bellhaven Meadows of Findlay", "1800 N Blanchard St", "Findlay", "OH", "45840", "", "Assisted Living", rev=700),  # revenue, no AR
        acct("A8", "Kettering Care Centre", "700 Far Hills Pike", "Kettering", "OH", "45429", "P3"),                # 3 copies, none under Bellhaven
        acct("A9", "Kettering Senior Campus", "700 Far Hills Pk", "Kettering", "OH", "45429", "P4"),
        acct("A9b", "Kettering Nursing & Rehabilitation", "700 Far Hills Pike", "Kettering", "OH", "45429", ""),
        acct("A10", "Bellhaven of Carlisle", "800 Hanover St", "Carlisle", "PA", "17013", "P1"),
        acct("A11", "Bellhaven of New Carlisle", "900 Jefferson St", "New Carlisle", "OH", "45344", "P1"),
        acct("A12", "Bellhaven of Coldwater", "12 Bay St", "Coldwater", "MI", "49036", "P1"),                       # not on website
        acct("A13", "Cedar Trail of Lorain", "77 Erie Ave", "Lorain", "OH", "44052", "P4"),                         # someone else's, leave alone
        acct("A14", "Union Square Senior Living", "240 Market St", "New Albany", "OH", "43054", "", "Assisted Living"),  # same town, other building
        acct("A15", "Bellhaven of Ashtabula", "PO Box 517", "Ashtabula", "OH", "44004", "P1", phone="(330) 555-0111"),   # PO box
        acct("A16", "Bellhaven of Portsmouth", "20 Gallia St", "Portsmouth", "OH", "45626", "P1"),                  # zip typo
        acct("A17", "Bellhaven of Sandusky", "30 Columbus Ave", "Sandusky", "OH", "44870", "P1", rev=800, ar=90),   # sold, billing hold
        acct("A18", "Millstone Care of Sandusky", "30 Columbus Ave", "Sandusky", "OH", "44870", "P5"),              # the new owner's account
    ]


def create_app():
    app = Flask(__name__)
    state = {"accounts": seed(), "next": 100}
    app.state = state
    find = lambda account_id: next((a for a in state["accounts"] if a["account_id"] == account_id), None)

    def card(s):
        return (f'<div class="card"><h3><a href="/communities/{s[0]}">{s[1]}</a></h3><div class="city">{s[3]}, {s[4]}</div>'
                "<div>" + "".join(f'<span class="badge">{c}</span>' for c in s[6]) + "</div></div>")

    def page(body):
        return ('<html><body><header><a class="logo" href="/">Bellhaven</a><nav><a href="/">Home</a>'
                f'<a href="/communities">Our Communities</a></nav></header><div class="wrap">{body}</div>'
                "<footer>Corporate Office: 400 Bellhaven Way, Columbus, OH</footer></body></html>")

    @app.get("/")
    def home():
        return page('<h1>Bellhaven</h1><div class="notice"><a href="/communities/bellhaven-meadows-of-findlay">Bellhaven Meadows of Findlay</a></div>')

    @app.get("/communities")
    def directory():
        listed = [s for s in SITE if s[9]]
        n = int(request.args.get("page", 1))
        nav = (f'<a href="/communities?page={n - 1}">Previous</a>' if n > 1 else "") + \
              (f'<a href="/communities?page={n + 1}">Next</a>' if n * 5 < len(listed) else "")
        return page(f"<p>Page {n} of 3 · {len(listed)} communities listed</p>" + "".join(map(card, listed[(n - 1) * 5:n * 5])) + nav)

    @app.get("/communities/<slug>")
    def detail(slug):
        s = next((s for s in SITE if s[0] == slug), None) or abort(404)
        return page(f'<h1>{s[1]}</h1><dl class="detail"><dt>Address</dt><dd>{s[2]}<br>{s[3]}, {s[4]} {s[5]}</dd>'
                    "<dt>Care Offerings</dt><dd>" + "".join(f'<span class="badge">{c}</span>' for c in s[6]) + "</dd>"
                    f"<dt>Administrator</dt><dd>{s[8]}</dd><dt>Phone</dt><dd>{s[7]}</dd></dl>")

    @app.before_request
    def auth():
        if request.path.startswith("/api/") and request.headers.get("Authorization") != f"Bearer {TOKEN}":
            abort(401)

    @app.get("/api/v1/me")
    def me():
        return jsonify({"candidate": "test"})

    @app.get("/api/v1/accounts")
    def list_accounts():
        rows = state["accounts"]
        if request.args.get("zip"):
            rows = [a for a in rows if a["billing_zip"] == request.args["zip"]]
        n, size = int(request.args.get("page", 1)), int(request.args.get("page_size", 50))
        return jsonify({"items": rows[(n - 1) * size:n * size], "total": len(rows), "page": n})

    @app.get("/api/v1/accounts/<account_id>")
    def get_account(account_id):
        return jsonify(find(account_id) or abort(404))

    @app.patch("/api/v1/accounts/<account_id>")
    def patch_account(account_id):
        a = find(account_id) or abort(404)
        changes = request.get_json()
        if "parent_name" in changes:
            abort(422)  # like the real API: parent_name is derived from parent_id and cannot be written
        a.update(changes)
        a["parent_name"] = PARENTS.get(a["parent_id"], "")
        return jsonify(a)

    @app.post("/api/v1/accounts")
    def post_account():
        state["next"] += 1
        a = {**acct(f"N{state['next']}", ""), **request.get_json()}
        a["parent_name"] = PARENTS.get(a["parent_id"], "")
        state["accounts"].append(a)
        return jsonify(a), 201

    @app.get("/api/v1/contacts")
    def contacts():
        rows = [{"contact_id": "C1", "account_id": "A15", "name": "Kai Roe", "title": "Administrator"},
                {"contact_id": "C2", "account_id": "A14", "name": "Dale Croft", "title": "Administrator"}]
        return jsonify({"items": rows if int(request.args.get("page", 1)) == 1 else [], "total": len(rows)})

    return app
