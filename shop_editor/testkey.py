from google import genai

client = genai.Client(api_key='AIzaSyDSCUxTLEml_4UYJ3IrPKTdpqLwHD00Lck')

# 列出所有可用的模型名称
for model in client.models.list():
    print(model.name)