"""Upload a staged folder to the Hugging Face Space (used by GitHub Actions)."""
import os
import sys

from huggingface_hub import HfApi


def main(folder):
    space = os.environ["HF_SPACE"]  # e.g. "annemariehorn/robotrack"
    api = HfApi(token=os.environ["HF_TOKEN"])
    api.create_repo(space, repo_type="space", space_sdk="docker", exist_ok=True)
    sha = os.getenv("GITHUB_SHA", "local")[:7]
    api.upload_folder(
        repo_id=space, repo_type="space", folder_path=folder,
        commit_message=f"Deploy {sha} from GitHub",
        delete_patterns=["*"],  # remove files that no longer exist on GitHub
    )
    user, name = space.split("/")
    print(f"Deployed. Dashboard: https://{user.lower()}-{name.lower()}.hf.space")


if __name__ == "__main__":
    main(sys.argv[1])
