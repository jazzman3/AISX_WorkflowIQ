import asyncio, json, sys, tempfile, unittest, time, io, shutil
from pathlib import Path
from unittest.mock import patch
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from PIL import Image,ImageDraw,ImageFont
from workflowiq.config import Settings
from workflowiq.security import Auth
from workflowiq.skills import extract_file
from fastapi import HTTPException
import base64

class Integrations(unittest.TestCase):
    def test_oidc_signature_issuer_audience_and_role(self):
        from types import SimpleNamespace
        s=Settings(tempfile.mktemp(),"oidc","","https://id.example","workflowiq","https://id.example/jwks","","","","","")
        a=Auth(s);key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        claims={"iss":s.issuer,"aud":s.audience,"iat":int(time.time()),"exp":int(time.time())+60,"sub":"reviewer","tenant_id":"A","role":"reviewer"}
        with patch.object(a.keys,"get_signing_key_from_jwt",return_value=SimpleNamespace(key=key.public_key())):
            self.assertEqual(a.verify(jwt.encode(claims,key,algorithm="RS256")).tenant,"A")
            with self.assertRaises(HTTPException):a.verify(jwt.encode({**claims,"aud":"wrong"},key,algorithm="RS256"))
            with self.assertRaises(HTTPException):a.verify(jwt.encode({**claims,"exp":int(time.time())-1},key,algorithm="RS256"))
            with self.assertRaises(HTTPException):a.verify(jwt.encode({**claims,"role":"unknown"},key,algorithm="RS256"))
    def test_mcp_stdio_protocol(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        async def run():
            p=StdioServerParameters(command=sys.executable,args=[str(Path("examples/mcp_demo_server.py").resolve())])
            async with stdio_client(p) as (r,w):
                async with ClientSession(r,w) as session:
                    await session.initialize()
                    tools=await session.list_tools()
                    self.assertEqual([x.name for x in tools.tools],["lookup_knowledge"])
                    result=await session.call_tool("lookup_knowledge",{"query":"outage"})
                    self.assertFalse(result.isError)
                    self.assertIn("synthetic service guideline",str(result.content))
        asyncio.run(asyncio.wait_for(run(),15))
    def test_llm_connector_and_internal_block(self):
        from workflowiq.skills import execute
        from types import SimpleNamespace
        import httpx
        s=SimpleNamespace(llm_url="https://provider.example/v1/chat/completions",llm_key="test",llm_model="fixture")
        payload={"text":"Fictional campaign","data_classification":"synthetic","redactions":{}}
        response=httpx.Response(200,json={"choices":[{"message":{"content":"Draft email user@example.com"}}]},request=httpx.Request("POST",s.llm_url))
        with patch("workflowiq.skills.httpx.post",return_value=response) as post:
            out=execute("marketing",payload,[],[],s)
            self.assertIn("[EMAIL_REDACTED]",out["result"]["model_draft"])
            execute("marketing",{**payload,"data_classification":"internal"},[],[],s)
            self.assertEqual(post.call_count,1)
    @unittest.skipUnless(shutil.which("tesseract"),"tesseract not installed")
    def test_ocr_image(self):
        img=Image.new("RGB",(900,160),"white")
        f=ImageFont.truetype("DejaVuSans.ttf",45)
        ImageDraw.Draw(img).text((20,20),"SERVICE OUTAGE",fill="black",font=f)
        b=io.BytesIO();img.save(b,format="PNG")
        text,_=extract_file(base64.b64encode(b.getvalue()).decode(),"image/png")
        self.assertIn("SERVICE OUTAGE",text.upper())
