Install
=======

Lite Version (Preview)
----------------------

TCCLI now offers a lightweight version with identical functionality and a significantly smaller footprint during use. Try it out with:

.. code-block:: sh

    pip install --pre tccli-intl-en

If you already have ``tccli-intl-en`` installed, add ``--upgrade`` to update to the lightweight version:

.. code-block:: sh

    pip install --pre --upgrade tccli-intl-en

If you need to roll back from the lightweight version to the standard version, uninstall the lightweight version first and then reinstall the standard version:

.. code-block:: sh

    pip uninstall tccli-intl-en
    pip install tccli-intl-en

Standard Version
----------------

.. code-block:: sh

    pip install tccli-intl-en
    complete -C 'tccli_completer' tccli

Configure
=========

.. code-block:: sh

    $  tccli configure
    TencentCloud API secretId [*abcd]:<YOUR_SECRET_ID>
    TencentCloud API secretKey [*abcd]:<YOUR_SECRET_KEY>
    region: ap-guangzhou
    output[json]:

SecretId: Cloud API key SecretId. SecretIKey: Cloud API key SecretKey. Region: Tencent Cloud services region. Please move to the corresponding product page to get the available region. Output: optional parameter, request return packet output format, support [ Json table text] three formats, default is json. For more information, please perform tccli configure help view.

Note: if the environment variable defines the relevant configuration, it takes precedence over the configuration file. They are TENCENTCLOUD. \_ SECRET \_ ID,TENCENTCLOUD \_ SECRET \_ KEY,TENCENTCLOUD \_ REGION .

Usage
=====

.. code-block:: sh

    tccli cvm RunInstances --InstanceChargeType POSTPAID_BY_HOUR --Placement '{"Zone":"ap-guangzhou-2"}' --InstanceType S1.SMALL1 --ImageId img-8toqc6s3 --SystemDisk '{"DiskType":"CLOUD_BASIC", "DiskSize":50}' --InternetAccessible '{"InternetChargeType":"TRAFFIC_POSTPAID_BY_HOUR","InternetMaxBandwidthOut":10,"PublicIpAssigned":true}' --InstanceCount 1 --InstanceName TCCLI-TEST --LoginSettings '{"Password":"P1easeChange1t@"}' --HostName TCCLI-HOST-NAME1


Note: If a parameter is not a basic type (number or string), you need to specify a json string format. For example, above parameter `Placement` is a dictionary object, so its format is a quoted json string `'{"Zone":"ap-guangzhou-2"}'`. For list type parameter, such as `SecurityGroupIds`, its format is a quoted json string like `["sg-1q2w3e4r"]`.

Debug Mode
----------

You can add ``--debug`` (or set the environment variable ``TCCLI_DEBUG=1``) to turn on debug logging and inspect detailed request and response logs:

.. code-block:: sh

    tccli cvm DescribeZones --debug
    # Or enable via environment variable
    TCCLI_DEBUG=1 tccli cvm DescribeZones

Compliance Notice
=================

Please prioritize using the ​default domain names configured in the SDK for each product. If using other domains, note that ​overseas domains may pose ​data compliance risks.

SSO Login and Shared Session Cache
==================================

TCCLI supports obtaining temporary access credentials via Tencent Cloud Organization SSO.

1. Basic usage (default mode; each profile signs in independently):

.. code-block:: sh

    # Configure the SSO authentication URL
    tccli sso configure --url https://your-sso-domain.com [--profile my-profile]

    # Sign in to obtain temporary credentials (optional: --uin, --rolename, --duration)
    tccli sso login [--profile my-profile] [--uin <UIN>] [--rolename <RoleName>] [--duration 7200]

    # Log out and delete the temporary credentials for the current profile
    tccli sso logout [--profile my-profile]

2. Enable shared SSO session cache mode (avoid repeated browser sign-in across profiles/accounts):

Disabled by default. Set the environment variable ``TCCLI_SSO_SESSION_CACHE`` to ``1``, ``true``, ``yes``, or ``on`` (case-insensitive) to enable it:

.. code-block:: sh

    # Linux / macOS
    export TCCLI_SSO_SESSION_CACHE=1

    # Windows (CMD)
    set TCCLI_SSO_SESSION_CACHE=1

Behavior when enabled:

- **Share one sign-in across profiles**: After the first browser sign-in for a given ``authUrl``, subsequent ``tccli sso login`` commands for other profiles or different ``--uin``/``--rolename`` values automatically reuse the cached session while it remains valid, without opening the browser again.
- **Automatic stale-cache cleanup**: If the cached session expires early on the server, the stale cache is cleared automatically upon error so running ``tccli sso login`` again initiates a fresh browser sign-in.
- **Logout behavior**: Running ``tccli sso logout`` removes the current profile's credential file and clears the shared session cache for its ``authUrl``. Existing temporary credentials of other profiles remain usable until they expire, after which they will no longer auto-refresh.

Multi-profile example:

.. code-block:: sh

    # Enable shared session cache
    export TCCLI_SSO_SESSION_CACHE=1

    # Initialize base settings and SSO URL for two profiles
    tccli configure set region ap-guangzhou output json --profile p1
    tccli configure set region ap-guangzhou output json --profile p2
    tccli sso configure --url https://your-sso-domain.com --profile p1
    tccli sso configure --url https://your-sso-domain.com --profile p2

    # First sign-in for p1 (opens browser once and populates the shared session cache)
    tccli sso login --profile p1 --uin <UIN_1> --rolename <Role_1>

    # Sign in for p2 (reuses the shared session cache and issues temporary credentials directly)
    tccli sso login --profile p2 --uin <UIN_2> --rolename <Role_2>
