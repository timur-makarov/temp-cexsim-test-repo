// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./IEntryPoint.sol";
import "./IAccount.sol";
import "./IPaymaster.sol";
import "./PackedUserOperation.sol";

/**
 * @title EntryPoint
 * @notice ERC-4337 v0.7 EntryPoint implementation for local Launchpad node and Polygon testnet.
 */
contract EntryPoint is IEntryPoint {
    using UserOperationLib for PackedUserOperation;

    mapping(address => uint256) private _deposits;
    mapping(address => mapping(uint192 => uint64)) private _nonces;

    receive() external payable {
        depositTo(msg.sender);
    }

    function depositTo(address account) public payable override {
        require(account != address(0), "EntryPoint: zero address");
        _deposits[account] += msg.value;
        emit Deposited(account, _deposits[account]);
    }

    function withdrawTo(address payable withdrawAddress, uint256 withdrawAmount) external override {
        require(withdrawAddress != address(0), "EntryPoint: zero withdraw address");
        require(_deposits[msg.sender] >= withdrawAmount, "EntryPoint: insufficient deposit");
        _deposits[msg.sender] -= withdrawAmount;
        emit Withdrawn(msg.sender, withdrawAddress, withdrawAmount);
        (bool success, ) = withdrawAddress.call{value: withdrawAmount}("");
        require(success, "EntryPoint: withdraw failed");
    }

    function balanceOf(address account) external view override returns (uint256) {
        return _deposits[account];
    }

    function getNonce(address sender, uint192 key) external view override returns (uint256) {
        return (uint256(key) << 64) | _nonces[sender][key];
    }

    function getUserOpHash(PackedUserOperation calldata userOp) public view override returns (bytes32) {
        bytes32 packedHash = keccak256(
            abi.encode(
                userOp.sender,
                userOp.nonce,
                keccak256(userOp.initCode),
                keccak256(userOp.callData),
                userOp.accountGasLimits,
                userOp.preVerificationGas,
                userOp.gasFees,
                keccak256(userOp.paymasterAndData)
            )
        );
        return keccak256(abi.encode(packedHash, address(this), block.chainid));
    }

    function handleOps(
        PackedUserOperation[] calldata ops,
        address payable beneficiary
    ) external override {
        require(beneficiary != address(0), "EntryPoint: invalid beneficiary");
        for (uint256 i = 0; i < ops.length; i++) {
            _handleOp(ops[i]);
        }
    }

    function _handleOp(PackedUserOperation calldata userOp) internal {
        address sender = userOp.sender;
        uint192 key = uint192(userOp.nonce >> 64);
        uint64 seq = uint64(userOp.nonce);

        require(_nonces[sender][key] == seq, "EntryPoint: invalid nonce");
        _nonces[sender][key] = seq + 1;

        // 1. Counterfactual deployment if initCode is present
        if (userOp.initCode.length > 0 && sender.code.length == 0) {
            address factory = address(bytes20(userOp.initCode[:20]));
            bytes memory initCallData = userOp.initCode[20:];
            (bool created, ) = factory.call(initCallData);
            require(created, "EntryPoint: initCode failed");
            require(sender.code.length > 0, "EntryPoint: sender not created");
            emit AccountDeployed(getUserOpHash(userOp), sender, factory, userOp.getPaymaster());
        }

        bytes32 opHash = getUserOpHash(userOp);
        address paymaster = userOp.getPaymaster();
        bytes memory context;

        // 2. Validate Paymaster if present
        if (paymaster != address(0)) {
            (context, ) = IPaymaster(paymaster).validatePaymasterUserOp(
                userOp,
                opHash,
                100_000
            );
        }

        // 3. Validate Account signature
        uint256 validationData = IAccount(sender).validateUserOp(userOp, opHash, 0);
        require(validationData == 0, "EntryPoint: signature validation failed");

        // 4. Execute UserOp callData
        bool success = false;
        uint256 startGas = gasleft();
        if (userOp.callData.length > 0) {
            (success, ) = sender.call(userOp.callData);
        }
        uint256 gasUsed = startGas - gasleft();

        // 5. Paymaster PostOp
        if (paymaster != address(0)) {
            IPaymaster(paymaster).postOp(
                success ? PostOpMode.opSucceeded : PostOpMode.opReverted,
                context,
                gasUsed,
                0
            );
        }

        emit UserOperationEvent(opHash, sender, paymaster, userOp.nonce, success, 0, gasUsed);
    }
}
