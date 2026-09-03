import os

api_content = """// API client configured for React Native
import axios from 'axios';

const API_BASE_URL = process.env.EXPO_PUBLIC_BACKEND_URL || 'https://inventoryapp-hyoz.onrender.com';
const HUB_BASE_URL = process.env.EXPO_PUBLIC_HUB_URL || 'http://localhost:8000';

// Create axios instance with proper configuration for React Native
const apiClient = axios.create({
    baseURL: API_BASE_URL,
    timeout: 30000, // 30s — Google Sheets can be slow on first call
    adapter: 'xhr',  // force browser adapter, avoid Node http/follow-redirects on web
    headers: {
        'Content-Type': 'application/json',
        'ngrok-skip-browser-warning': 'true',  // Bypass ngrok warning page
    },
});

const hubClient = axios.create({
    baseURL: HUB_BASE_URL,
    timeout: 15000,
    adapter: 'xhr',
    headers: { 'Content-Type': 'application/json' },
});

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

# Also ensure mto.tsx has hubClient batch post in both locations
mto_paths = [
    r"D:\project\Inventory App_Offline_HUB\inventory\frontend\app\transactions\mto.tsx",
    r"D:\inventory\frontend\app\transactions\mto.tsx",
]

for p in mto_paths:
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            content = f.read()
        
        # 1. import
        if "import apiClient from '../../lib/api';" in content:
            content = content.replace("import apiClient from '../../lib/api';", "import apiClient, { hubClient } from '../../lib/api';", 1)
        
        # 2. batch call
        old_call1 = """        try {
            await apiClient.post('/api/mto', {
                employee_name: user.name,
                project: selectedProject,
                entries: validEntries,
            });

            setSuccessModal({ visible: true, count: validEntries.length });"""

        old_call2 = """        try {
            await Promise.all(
                validEntries.map((entry) =>
                    hubClient.post('/api/queue', {
                        transaction_type: 'mto',
                        employee_name: user?.name,
                        payload: {
                            part: entry.cbf_part_number,
                            employee: user?.name,
                            project: selectedProject,
                            qty: entry.pulled_quantity > 0 ? entry.pulled_quantity : entry.required_quantity,
                        },
                    })
                )
            );

            setSuccessModal({ visible: true, count: validEntries.length });"""

        new_call = """        try {
            await hubClient.post('/api/queue', {
                transaction_type: 'mto',
                employee_name: user?.name,
                payload: {
                    employee: user?.name,
                    project: selectedProject,
                    items: validEntries.map((entry) => ({
                        part: entry.cbf_part_number,
                        qty: entry.pulled_quantity > 0 ? entry.pulled_quantity : entry.required_quantity,
                    })),
                },
            });

            setSuccessModal({ visible: true, count: validEntries.length });"""

        if old_call1 in content:
            content = content.replace(old_call1, new_call, 1)
        elif old_call2 in content:
            content = content.replace(old_call2, new_call, 1)

        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"Verified/Updated {p}")
