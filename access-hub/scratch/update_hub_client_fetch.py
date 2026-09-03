import os

api_content = """// API client configured for React Native
import axios from 'axios';

const API_BASE_URL = process.env.EXPO_PUBLIC_BACKEND_URL || 'https://inventoryapp-hyoz.onrender.com';
const HUB_BASE_URL = process.env.EXPO_PUBLIC_HUB_URL || 'http://localhost:8000';

// Create axios instance with proper configuration for React Native
const apiClient = axios.create({
    baseURL: API_BASE_URL,
    timeout: 30000, // 30s — Google Sheets can be slow on first call
    headers: {
        'Content-Type': 'application/json',
        'ngrok-skip-browser-warning': 'true',  // Bypass ngrok warning page
    },
});

const hubClient = {
    post: async (path: string, body: any) => {
        const response = await fetch(`${HUB_BASE_URL}${path}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        if (!response.ok) {
            const errorText = await response.text();
            throw new Error(`Hub request failed (${response.status}): ${errorText}`);
        }
        return { data: await response.json() };
    },
};

export default apiClient;
export { API_BASE_URL, hubClient };
"""

api_paths = [
    r"D:\project\Inventory App_Offline_HUB\inventory\frontend\lib\api.ts",
    r"D:\inventory\frontend\lib\api.ts",
]

for p in api_paths:
    if os.path.exists(os.path.dirname(p)):
        with open(p, "w", encoding="utf-8") as f:
            f.write(api_content)
        print(f"Updated {p}")
