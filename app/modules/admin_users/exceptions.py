from app.common.exceptions import ConflictException, NotFoundException, UnprocessableException


class AdminUserNotFoundException(NotFoundException):
    error_code = "admin_users.not_found"
    message = "Admin not found."


class AdminEmailTakenException(ConflictException):
    error_code = "admin_users.email_taken"
    message = "An admin with that email already exists. Send them a new link instead."


class AdminSelfChangeException(ConflictException):
    error_code = "admin_users.self_change"
    message = "You can't remove your own admin access. Ask another admin."


class AdminLastAdminException(ConflictException):
    error_code = "admin_users.last_admin"
    message = "There must always be at least one active admin."


class AdminInactiveException(ConflictException):
    error_code = "admin_users.inactive"
    message = "Turn this admin back on before sending a link."


class AdminRoleNotFoundException(NotFoundException):
    error_code = "admin_roles.not_found"
    message = "Role not found."


class AdminRoleLockedException(ConflictException):
    error_code = "admin_roles.locked"
    message = "The Admin role always has every permission and can't be changed."


class AdminPermissionUnknownException(UnprocessableException):
    error_code = "admin_roles.permission_unknown"
    message = "One of these permissions doesn't exist. Reload the page and try again."


# Raised only by the roles script (python -m app.cli): roles are never made or removed on a screen.


class AdminRoleNameInvalidException(UnprocessableException):
    error_code = "admin_roles.name_invalid"
    message = "A role name needs 2 to 40 characters."


class AdminRoleNameTakenException(ConflictException):
    error_code = "admin_roles.name_taken"
    message = "A role with that name already exists."


class AdminRoleBuiltInException(ConflictException):
    error_code = "admin_roles.built_in"
    message = (
        "Admin and Reviewer are built in: they can't be renamed or deleted "
        "(Reviewer's ticks can still be changed)."
    )


class AdminRoleInUseException(ConflictException):
    error_code = "admin_roles.in_use"
    message = "People still have this role. Give them another role first."
