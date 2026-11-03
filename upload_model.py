import sys
from huggingface_hub import HfApi, create_repo, login

if len(sys.argv) > 1:
    login(token=sys.argv[1])
else:
    login()  # interactive prompt

api = HfApi()
create_repo("isamwata/belgian-staatsblad-model", repo_type="model", exist_ok=True)
print("Uploading model files...")
api.upload_folder(
    folder_path="./model",
    repo_id="isamwata/belgian-staatsblad-model",
    repo_type="model",
)
print("Done! Model is now at: https://huggingface.co/isamwata/belgian-staatsblad-model")
