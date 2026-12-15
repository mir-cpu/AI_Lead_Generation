"""Manual Jobber client creation with short-lived, contractor-scoped OAuth grants."""
import jobber_auth
import http.client
import json
import os
import re


def grant(cid):
    try:
        record=json.loads(os.environ.get("JOBBER_GRANTS","{}")).get(cid)
        if (isinstance(record,dict) and all(isinstance(record.get(k),str) and
                record[k].strip() for k in ("account","access_token")) and
                re.fullmatch(r"\d{4}-\d\d-\d\d",os.getenv("JOBBER_VERSION",""))):
            return record
    except (ValueError,AttributeError):
        pass
    return None


def preview(row,db):
    if jobber_auth.enabled():
        account=jobber_auth.connected(db,row["contractor_id"])
        auth={"account":account} if account else None
    else:
        auth=grant(row["contractor_id"])
    names=row["customer_name"].split(None,1)
    if auth and len(names)==2:
        return dict(account=auth["account"],company=row["name"],first=names[0],
                    last=names[1],email=row["customer_email"])


def graphql(token,query,variables):
    conn=http.client.HTTPSConnection("api.getjobber.com",timeout=7)
    try:
        conn.request("POST","/api/graphql",json.dumps(dict(query=query,variables=variables)),{
            "Authorization":"Bearer "+token,"Content-Type":"application/json",
            "X-JOBBER-GRAPHQL-VERSION":os.environ["JOBBER_VERSION"]})
        res=conn.getresponse()
        if res.status!=200:
            raise ValueError("Jobber request failed")
        data=json.loads(res.read(65536))
        if data.get("errors"):
            raise ValueError("Jobber rejected the request")
        return data["data"]
    finally:
        conn.close()


def create(cid,action,db=None):
    auth=jobber_auth.access(db,cid) if jobber_auth.enabled() else grant(cid)
    if not auth or auth["account"]!=action["account"]:
        raise ValueError("Grant changed")
    token=auth["access_token"]
    account=graphql(token,"query { account { id } }",{})["account"]["id"]
    if account!=auth["account"]:
        raise ValueError("Account mismatch")
    result=graphql(token,"""mutation AddClient($first:String!,$last:String!,$email:String!){
        clientCreate(input:{firstName:$first,lastName:$last,
        emails:[{description:MAIN,primary:true,address:$email}]}){
            client{id} userErrors{message path}
        }}""",{k:action[k] for k in ("first","last","email")})["clientCreate"]
    if result["userErrors"]!=[] or not result["client"]["id"]:
        raise ValueError("Client creation unconfirmed")
    return result["client"]["id"]
