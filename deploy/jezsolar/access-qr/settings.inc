if "jezsolar_access" not in INSTALLED_APPS:
    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_access"]
if "jezsolar_access.public.InvitationMiddleware" not in MIDDLEWARE:
    MIDDLEWARE = [*MIDDLEWARE, "jezsolar_access.public.InvitationMiddleware"]
