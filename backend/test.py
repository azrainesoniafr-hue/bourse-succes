import requests

CODE_ANALYSIS_API_KEY = "YQ98YWA-EFNMXPD-J3YJR1G-Y313RNQ"
ANYTHINGLLM_URL = "http://127.0.0.1:3001"
WORKSPACE_SLUG = "code-analysis"

def test_api():
    url = f"{ANYTHINGLLM_URL}/api/v1/workspace/{WORKSPACE_SLUG}/chat"
    headers = {
        "Authorization": f"Bearer {CODE_ANALYSIS_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {"message": "test", "mode": "chat"}
    
    print("🧪 Test de l'API...")
    
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=10)
        print(f"Status: {response.status_code}")
        
        if response.status_code == 200:
            print("✅ API fonctionne parfaitement !")
            return True
        else:
            print(f"❌ Erreur: {response.text}")
            return False
    except Exception as e:
        print(f"❌ Exception: {e}")
        return False

test_api()
