"""Read employer Workday APIs with the profile's country scopes."""

LABEL = 'Workday'


def read(execute, queries, settings):
    return execute('workday', queries)
