from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import asyncio
from playwright.async_api import async_playwright
import base64

app = FastAPI()

# Permitir que tu página web se conecte a esta API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # En producción cambia por el dominio de tu página
    allow_methods=["*"],
    allow_headers=["*"],
)

# Diccionario temporal para guardar las sesiones del navegador en memoria
# NOTA: Para producción avanzada se recomienda usar Redis
sesiones_activas = {}

class ConsultaRequest(BaseModel):
    session_id: str
    placa: str
    captcha_texto: str

@app.get("/api/obtener-captcha")
async def obtener_captcha():
    """ Abre REPUVE en segundo plano, toma el captcha y lo manda a tu web """
    playwright = await async_playwright().start()
    browser = await playwright.chromium.launch(headless=True)
    context = await browser.new_context()
    page = await context.new_page()
    
    # URL oficial de consulta ciudadana del REPUVE
    await page.goto("https://www.repuve-consultas.com.mx/consulta-ciudadana") 
    
    # Localizar el elemento de la imagen del captcha en el HTML actual
    # (Los selectores 'input' e 'img' deben revisarse con el inspector de elementos del REPUVE actual)
    captcha_element = await page.query_selector("img#captcha_image_id") 
    
    if not captcha_element:
        await browser.close()
        raise HTTPException(status_code=500, detail="No se pudo cargar el captcha del REPUVE")
    
    # Tomar captura de pantalla solo al captcha y convertirlo a Base64 para enviarlo por internet
    captcha_bytes = await captcha_element.screenshot()
    captcha_base64 = base64.b64encode(captcha_bytes).decode('utf-8')
    
    # Guardamos la sesión del navegador abierta para que no se pierda el flujo
    session_id = str(hash(page))
    sesiones_activas[session_id] = {
        "browser": browser,
        "page": page
    }
    
    return {
        "session_id": session_id,
        "captcha_image": f"data:image/png;base64,{captcha_base64}"
    }

@app.post("/api/consultar")
async def consultar_vehiculo(req: ConsultaRequest):
    """ Recibe el captcha que el usuario escribió en tu web y ejecuta la búsqueda """
    sesion = sesiones_activas.get(req.session_id)
    if not sesion:
        raise HTTPException(status_code=400, detail="La sesión ha expirado, recarga el captcha.")
    
    page = sesion["page"]
    browser = sesion["browser"]
    
    try:
        # 1. Llenar los campos en la página del REPUVE
        await page.fill("input#placa_input_id", req.placa)
        await page.fill("input#captcha_input_id", req.captcha_texto)
        
        # 2. Dar click en el botón de enviar
        await page.click("button#btn_enviar_id")
        
        # 3. Esperar a que carguen los resultados
        await page.wait_for_timeout(3000) # Espera 3 segundos o usa wait_for_selector
        
        # 4. Extraer los textos usando selectores CSS modernos (Reemplaza los IDs por los reales)
        marca = await page.locator("#resultado_marca").inner_text()
        modelo = await page.locator("#resultado_modelo").inner_text()
        vin = await page.locator("#resultado_vin").inner_text()
        status_robo = await page.locator("#resultado_estatus").inner_text()
        
        # Estructurar la respuesta en un JSON limpio para tu frontend
        datos_vehiculo = {
            "marca": marca.strip(),
            "modelo": modelo.strip(),
            "vin": vin.strip(),
            "reporte_robo": True if "ROBO" in status_robo.upper() else False,
            "texto_original_robo": status_robo.strip()
        }
        
        return datos_vehiculo

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al extraer los datos: {str(e)}")
    
    finally:
        # Cerrar el navegador para no saturar la memoria del servidor
        await browser.close()
        del sesiones_activas[req.session_id]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)