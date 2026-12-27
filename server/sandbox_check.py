"""Read-only desktop checks for isolated provider test accounts. No files or shell secrets."""
import http.client
import json
import queue
import re
import threading


def check(provider,token,version="",expected=""):
    if not token or not token.isascii() or any(c.isspace() for c in token):
        return "Enter a token without spaces."
    headers={"Authorization":"Bearer "+token}
    if provider=="Stripe":
        if not re.fullmatch(r"(sk|rk)_test_[A-Za-z0-9_]+",token):
            return "Use a Stripe sandbox secret or restricted test key. Live keys are blocked."
        host,path,method,body="api.stripe.com","/v1/checkout/sessions?limit=1","GET",None
    elif provider=="Jobber":
        if not re.fullmatch(r"\d{4}-\d\d-\d\d",version) or not expected:
            return "Supply the API version and expected developer test account ID."
        host,path,method="api.getjobber.com","/api/graphql","POST"
        headers.update({"Content-Type":"application/json","X-JOBBER-GRAPHQL-VERSION":version})
        body=json.dumps({"query":"query TestAccount { account { id } }"})
    else:
        return "Unknown provider."
    conn=http.client.HTTPSConnection(host,timeout=12)
    try:
        conn.request(method,path,body,headers)
        res=conn.getresponse()
        if res.status!=200:
            return f"{provider} returned HTTP {res.status}. Check test access and permissions."
        data=json.loads(res.read(131072))
        if provider=="Stripe":
            if data.get("object")!="list" or not isinstance(data.get("data"),list) or any(
                    row.get("livemode") is not False for row in data["data"]):
                return "Could not confirm test mode."
            return "Stripe test access verified for reading Checkout Sessions."
        if data.get("errors") or data["data"]["account"]["id"]!=expected:
            return "Jobber account mismatch or query error."
        return "Jobber account ID matched. Account read access verified."
    except (http.client.HTTPException,OSError,ValueError,KeyError,TypeError,AttributeError):
        return "Verification incomplete. Check connectivity and token validity."
    finally:
        conn.close()


def main():
    import tkinter as tk
    from tkinter import ttk
    root=tk.Tk()
    root.title("One Call One Pro | Provider checks")
    tabs=ttk.Notebook(root)
    tabs.pack(padx=18,pady=16)
    def tab(provider):
        panel=ttk.Frame(tabs,padding=16)
        tabs.add(panel,text=provider)
        ttk.Label(panel,text="Read-only check · No contacts, messages or payments created").pack()
        labels=["Stripe sandbox key"] if provider=="Stripe" else [
            "Jobber test account access token","Active GraphQL version (YYYY-MM-DD)","Expected account ID"]
        fields=[]
        for i,label in enumerate(labels):
            ttk.Label(panel,text=label).pack(anchor="w",pady=(12,3))
            field=ttk.Entry(panel,width=60,show="*" if i==0 else "",exportselection=False)
            field.pack(fill="x")
            fields.append(field)
        result=ttk.Label(panel,wraplength=430)
        responses=queue.Queue()
        def poll():
            if responses.empty():
                root.after(100,poll)
                return
            result.config(text=responses.get())
            button.config(state="normal")
        def run():
            values=[f.get().strip() for f in fields]
            fields[0].delete(0,"end")
            button.config(state="disabled")
            result.config(text="Checking…")
            threading.Thread(target=lambda:responses.put(check(provider,*values)),daemon=True).start()
            poll()
        button=ttk.Button(panel,text="Verify "+provider,command=run)
        button.pack(pady=15)
        result.pack()
    tab("Jobber")
    tab("Stripe")
    root.mainloop()


if __name__=="__main__":
    main()
