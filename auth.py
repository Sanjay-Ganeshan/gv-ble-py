import win32cred


def get_api_key():
    return win32cred.CredRead(TargetName="govee-api", Type=win32cred.CRED_TYPE_GENERIC)["CredentialBlob"].decode("utf-8")


if __name__ == "__main__":
    print(get_api_key())